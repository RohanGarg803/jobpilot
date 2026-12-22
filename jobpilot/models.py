from dataclasses import dataclass, field


@dataclass
class Job:
    source: str          # greenhouse | lever | ashby
    company: str         # board token, e.g. "cred"
    job_id: str
    title: str
    location: str
    url: str             # public posting page
    apply_url: str       # page that holds the application form
    description: str = ""
    employment_type: str = ""   # "Intern", "Full-time", ... when the board says
    country: str = ""
    remote: bool = False
    posted_at: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def uid(self) -> str:
        return f"{self.source}:{self.company}:{self.job_id}"

    @property
    def company_name(self) -> str:
        return self.extra.get("company_name") or self.company.replace("-", " ").title()
