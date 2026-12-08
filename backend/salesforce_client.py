import time

from simple_salesforce import Salesforce
from simple_salesforce.exceptions import SalesforceAuthenticationFailed
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential
import structlog

from config import settings

log = structlog.get_logger()

# After a failed login, wait this long before trying again. Every failed
# attempt counts toward Salesforce's lockout limit, so don't hammer it.
AUTH_FAILURE_COOLDOWN_SECONDS = 600


class SalesforceClient:
    def __init__(self):
        # Connect lazily so a bad credential doesn't crash the app at startup.
        self._sf: Salesforce | None = None
        self.last_error: str | None = None
        self._auth_failed_at: float | None = None
        self.domain_in_use: str | None = None
        self.auth_method: str | None = None

    @property
    def sf(self) -> Salesforce:
        if self._sf is None:
            if (self._auth_failed_at is not None
                    and time.time() - self._auth_failed_at < AUTH_FAILURE_COOLDOWN_SECONDS):
                raise SalesforceAuthenticationFailed(
                    "LOGIN_COOLDOWN",
                    f"Previous login failed ({self.last_error}); not retrying for "
                    f"{AUTH_FAILURE_COOLDOWN_SECONDS // 60} minutes. Fix credentials and redeploy.",
                )
            use_oauth = bool(settings.sf_consumer_key and settings.sf_consumer_secret)
            if use_oauth:
                # Client credentials flow needs the org's My Domain, not login/test.
                domain = settings.sf_domain
                if domain in ("login", "test") and settings.sf_fallback_domain:
                    domain = settings.sf_fallback_domain
                domains = [domain]
            else:
                domains = [settings.sf_domain]
                if settings.sf_fallback_domain and settings.sf_fallback_domain != settings.sf_domain:
                    domains.append(settings.sf_fallback_domain)

            errors = []
            for domain in domains:
                try:
                    if use_oauth:
                        self._sf = Salesforce(
                            consumer_key=settings.sf_consumer_key,
                            consumer_secret=settings.sf_consumer_secret,
                            domain=domain,
                        )
                    else:
                        self._sf = Salesforce(
                            username=settings.sf_username,
                            password=settings.sf_password,
                            security_token=settings.sf_security_token,
                            domain=domain,
                        )
                    self.auth_method = "oauth_client_credentials" if use_oauth else "soap_password"
                    self.last_error = None
                    self._auth_failed_at = None
                    self.domain_in_use = domain
                    log.info("salesforce_connected", domain=domain)
                    return self._sf
                except Exception as e:
                    errors.append((domain, e))
                    log.error("salesforce_login_failed", domain=domain, error=f"{type(e).__name__}: {e}")

            self.last_error = "; ".join(f"[{d}] {type(e).__name__}: {e}" for d, e in errors)
            # Only back off on real credential rejections, not timeouts/outages.
            if any(s in str(e) for _, e in errors for s in ("INVALID_LOGIN", "invalid_client", "invalid_grant")):
                self._auth_failed_at = time.time()
            raise errors[-1][1]
        return self._sf

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(min=2, max=10),
        retry=retry_if_not_exception_type(SalesforceAuthenticationFailed),
        reraise=True,
    )
    def query(self, soql: str) -> list[dict]:
        result = self.sf.query_all(soql)
        return result.get("records", [])

    def get_historical_cases(self, limit: int = 5000) -> list[dict]:
        soql = f"""
            SELECT Id, CaseNumber, Subject, Description, Status, Type,
                   Priority, Origin, ClosedDate, CreatedDate,
                   Contact.Name, Contact.Email, Owner.Name
            FROM Case
            ORDER BY ClosedDate DESC
            LIMIT {limit}
        """
        cases = self.query(soql)
        log.info("fetched_historical_cases", count=len(cases))

        for case in cases:
            case_id = case["Id"]
            case["Comments"] = self._safe_query(self._get_comments, case_id)
            case["Emails"] = self._safe_query(self._get_emails, case_id)
            case["FeedItems"] = self._safe_query(self._get_feed_items, case_id)

        return cases

    def get_case_by_id(self, case_id: str) -> dict:
        soql = f"""
            SELECT Id, CaseNumber, Subject, Description, Status, Type,
                   Priority, Origin, CreatedDate,
                   Contact.Name, Contact.Email, Owner.Name
            FROM Case
            WHERE Id = '{case_id}'
        """
        cases = self.query(soql)
        if not cases:
            raise ValueError(f"Case not found: {case_id}")

        case = cases[0]
        case["Comments"] = self._safe_query(self._get_comments, case_id)
        case["Emails"] = self._safe_query(self._get_emails, case_id)
        case["FeedItems"] = self._safe_query(self._get_feed_items, case_id)
        return case

    def update_case(self, case_id: str, data: dict):
        self.sf.Case.update(case_id, data)
        log.info("case_updated", case_id=case_id, fields=list(data.keys()))

    def _safe_query(self, fn, case_id: str) -> list[dict]:
        try:
            return fn(case_id)
        except Exception as e:
            log.warning("sub_query_failed", case_id=case_id, fn=fn.__name__, error=str(e))
            return []

    def _get_comments(self, case_id: str) -> list[dict]:
        soql = f"""
            SELECT CommentBody, CreatedDate, CreatedBy.Name
            FROM CaseComment
            WHERE ParentId = '{case_id}'
            ORDER BY CreatedDate ASC
        """
        return self.query(soql)

    def _get_emails(self, case_id: str) -> list[dict]:
        soql = f"""
            SELECT Subject, TextBody, FromAddress, ToAddress, CreatedDate
            FROM EmailMessage
            WHERE ParentId = '{case_id}'
            ORDER BY CreatedDate ASC
        """
        return self.query(soql)

    def _get_feed_items(self, case_id: str) -> list[dict]:
        soql = f"""
            SELECT Body, CreatedDate, CreatedBy.Name
            FROM FeedItem
            WHERE ParentId = '{case_id}' AND Body != null
            ORDER BY CreatedDate ASC
        """
        return self.query(soql)
