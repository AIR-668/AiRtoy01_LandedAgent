"""ATS keyword extraction and Before → After coverage report (INTERFACES §4).

:func:`extract_keywords` finds the hard skills a job description asks for, using a curated
lexicon of tech / product / practice terms with aliases (``k8s`` → Kubernetes, ``golang`` → Go,
``postgres`` → PostgreSQL …) plus JD-specific capitalised terms that occur at least twice.
:func:`ats_report` compares how many of them the Master Résumé text and the tailored text cover.

The same lexicon backs :func:`match_terms`, which :mod:`landed_agent.fact_audit` uses to treat
aliases as equal and to catch technologies and employers that a bullet's cited facts do not
mention. Matching is word-boundary aware; ambiguous names (Go, Rust, Swift, Spring, React,
Stripe …) only match with their exact capitalisation, so "good", "going" or "rust" never count as
a language — :func:`lowercase_brand` lets the audit flag "in rust" / "for stripe" separately.
In a JD, an ambiguous name at the start of a sentence ("Go above and beyond", "Spring 2026
internship", "Excel in …") only counts when a tech word follows it ("Go services", "React, Vue").
Company names (kind ``company``) are audited but never returned as ATS keywords.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field

from landed_agent.fact_bank import GENERIC_WORDS, _is_initial, extract_proper_nouns
from landed_agent.schemas import single_line

__all__ = [
    "LEXICON",
    "AtsReport",
    "AtsRow",
    "LexiconMatch",
    "Term",
    "ats_report",
    "canonical_term",
    "extract_keywords",
    "format_pct",
    "lowercase_brand",
    "match_terms",
]

TermKind = Literal["tech", "practice", "company"]
_KINDS: dict[str, TermKind] = {"t": "tech", "p": "practice", "c": "company"}

# canonical | kind (t = tech, p = practice, c = company) | case-insensitive aliases |
# case-sensitive aliases.
# The canonical name is matched case-insensitively unless it is listed in the last column.
_TABLE = """
Python | t | python3 |
Java | t | |
JavaScript | t | js, ecmascript |
TypeScript | t | ts |
Go | t | golang | Go
Rust | t | | Rust
C++ | t | cpp |
C# | t | csharp |
Ruby | t | | Ruby
PHP | t | |
Scala | t | |
Kotlin | t | |
Swift | t | | Swift
Objective-C | t | objc |
Elixir | t | | Elixir
Erlang | t | |
Haskell | t | |
Clojure | t | |
OCaml | t | |
F# | t | |
Perl | t | | Perl
Lua | t | |
Bash | t | | Bash
PowerShell | t | |
SQL | t | |
NoSQL | t | |
PL/SQL | t | |
T-SQL | t | tsql |
GraphQL | t | |
MATLAB | t | |
Julia | t | | Julia
Dart | t | | Dart
Groovy | t | | Groovy
Solidity | t | | Solidity
WebAssembly | t | wasm |
Verilog | t | |
VHDL | t | |
HTML | t | html5 |
CSS | t | css3 |
Sass | t | scss | Sass
React | t | react.js, reactjs | React
React Native | t | |
Next.js | t | nextjs |
Vue.js | t | vuejs | Vue
Angular | t | angularjs | Angular
Svelte | t | |
Redux | t | |
Tailwind CSS | t | tailwind |
Webpack | t | |
jQuery | t | |
Storybook | t | | Storybook
Flutter | t | | Flutter
SwiftUI | t | |
Jetpack Compose | t | |
iOS | t | |
Android | t | |
Node.js | t | nodejs | Node
Express | t | express.js, expressjs | Express
NestJS | t | |
Django | t | |
Flask | t | | Flask
FastAPI | t | |
Ruby on Rails | t | ror | Rails
Spring | t | | Spring
Spring Boot | t | |
Hibernate | t | | Hibernate
.NET | t | dotnet, .net core |
ASP.NET | t | |
Laravel | t | |
gRPC | t | |
Protocol Buffers | t | protobuf |
Apache Thrift | t | | Thrift
Apache Avro | t | avro |
REST | p | restful, rest api, rest apis | REST
OpenAPI | t | swagger |
WebSockets | t | websocket |
Celery | t | | Celery
Sidekiq | t | |
Temporal | t | | Temporal
AWS | t | amazon web services |
GCP | t | google cloud, google cloud platform |
Azure | t | microsoft azure |
EC2 | t | amazon ec2 |
S3 | t | amazon s3 |
AWS Lambda | t | | Lambda
DynamoDB | t | |
Amazon RDS | t | | RDS
Amazon Aurora | t | | Aurora
SQS | t | |
SNS | t | |
Kinesis | t | |
EKS | t | |
ECS | t | |
Fargate | t | |
CloudWatch | t | |
CloudFormation | t | |
AWS IAM | t | | IAM
Step Functions | t | |
API Gateway | t | |
BigQuery | t | |
Bigtable | t | |
Cloud Spanner | t | | Spanner
Pub/Sub | t | |
GKE | t | |
Cloud Run | t | |
AKS | t | |
Heroku | t | |
Vercel | t | |
Cloudflare | t | |
DigitalOcean | t | |
OpenStack | t | |
Kubernetes | t | k8s |
Docker | t | |
Helm | t | | Helm
Terraform | t | |
Pulumi | t | |
Ansible | t | |
Chef | t | | Chef
Puppet | t | | Puppet
Istio | t | |
Envoy | t | | Envoy
Linkerd | t | |
Consul | t | | Consul
HashiCorp Vault | t | |
Nomad | t | | Nomad
Nginx | t | |
HAProxy | t | |
Linux | t | |
Unix | t | |
Jenkins | t | | Jenkins
GitHub Actions | t | |
GitLab CI | t | |
CircleCI | t | |
Travis CI | t | |
Buildkite | t | |
Argo CD | t | argocd |
Spinnaker | t | | Spinnaker
Bazel | t | |
Gradle | t | |
Maven | t | | Maven
Git | t | |
GitHub | t | |
GitLab | t | |
Bitbucket | t | |
VMware | t | |
etcd | t | |
ZooKeeper | t | |
PostgreSQL | t | postgres, psql |
MySQL | t | |
MariaDB | t | |
SQLite | t | |
Oracle Database | t | | Oracle
SQL Server | t | mssql, microsoft sql server |
MongoDB | t | mongo |
Cassandra | t | | Cassandra
ScyllaDB | t | |
CockroachDB | t | |
Vitess | t | |
TigerBeetle | t | |
YugabyteDB | t | yugabyte |
TiDB | t | |
FoundationDB | t | |
Redpanda | t | |
Redis | t | |
Memcached | t | |
Elasticsearch | t | elastic search |
OpenSearch | t | |
Solr | t | |
ClickHouse | t | |
Snowflake | t | | Snowflake
Databricks | t | |
Amazon Redshift | t | redshift |
Apache Druid | t | | Druid
Apache Pinot | t | | Pinot
Neo4j | t | |
InfluxDB | t | |
TimescaleDB | t | |
Couchbase | t | |
DuckDB | t | |
Kafka | t | apache kafka |
Kafka Streams | t | |
RabbitMQ | t | |
Apache Pulsar | t | | Pulsar
NATS | t | | NATS
ActiveMQ | t | |
ZeroMQ | t | |
Apache Flink | t | flink |
Apache Spark | t | pyspark | Spark
Hadoop | t | |
Apache Hive | t | | Hive
Presto | t | |
Trino | t | |
Apache Airflow | t | | Airflow
dbt | t | | dbt
Dagster | t | |
Apache Beam | t | | Beam
pandas | t | |
NumPy | t | |
SciPy | t | |
Jupyter | t | |
PyTorch | t | |
TensorFlow | t | |
JAX | t | | JAX
Keras | t | |
scikit-learn | t | sklearn |
XGBoost | t | |
LightGBM | t | |
Hugging Face | t | huggingface |
LangChain | t | |
LlamaIndex | t | |
CUDA | t | |
MLflow | t | |
Kubeflow | t | |
Ray | t | | Ray
Prometheus | t | | Prometheus
Grafana | t | |
OpenTelemetry | t | otel |
Jaeger | t | | Jaeger
Zipkin | t | |
Datadog | t | |
New Relic | t | |
Splunk | t | |
Sentry | t | | Sentry
PagerDuty | t | |
ELK Stack | t | | ELK
Kibana | t | |
Logstash | t | |
pytest | t | |
JUnit | t | |
Jest | t | | Jest
Cypress | t | | Cypress
Selenium | t | | Selenium
Playwright | t | | Playwright
Postman | t | | Postman
JMeter | t | |
Jira | t | |
Confluence | t | | Confluence
Figma | t | |
Tableau | t | | Tableau
Looker | t | | Looker
Power BI | t | |
Microsoft Excel | t | | Excel
Salesforce | t | |
OAuth | t | oauth2, oauth 2.0 |
OpenID Connect | t | oidc |
SAML | t | |
JWT | t | |
TLS | t | ssl, mtls |
TCP/IP | t | |
DNS | t | | DNS
WebRTC | t | |
Raft | t | | Raft
Paxos | t | |
Distributed Systems | p | distributed system |
Microservices | p | microservice, micro-services, microservice architecture |
Event-Driven Architecture | p | event-driven | EDA
Event Sourcing | p | event-sourced, event sourced |
CQRS | p | |
Domain-Driven Design | p | | DDD
Idempotency | p | idempotent, idempotency key, idempotency keys |
Exactly-Once Semantics | p | exactly-once |
At-Least-Once Delivery | p | at-least-once |
Observability | p | |
CI/CD | p | cicd, ci-cd |
Continuous Integration | p | | CI
Continuous Delivery | p | continuous deployment | CD
DevOps | p | |
Infrastructure as Code | p | | IaC
Site Reliability Engineering | p | | SRE
On-Call | p | on-call rotation |
Incident Response | p | incident management |
Chaos Engineering | p | |
Load Testing | p | |
Performance Tuning | p | performance optimization, performance engineering |
Caching | p | cache, cached |
Rate Limiting | p | rate limiter, rate-limiting |
Load Balancing | p | load balancer |
Sharding | p | |
Replication | p | replicated |
Concurrency | p | |
Multithreading | p | multi-threading |
Stream Processing | p | |
Batch Processing | p | |
ETL | p | | ELT
Data Pipelines | p | data pipeline |
Data Modeling | p | data modelling |
Data Warehousing | p | data warehouse |
System Design | p | |
API Design | p | |
Scalability | p | |
High Availability | p | |
Fault Tolerance | p | fault-tolerant |
Disaster Recovery | p | |
Low Latency | p | low-latency |
Multi-Tenancy | p | multi-tenant |
Serverless | p | |
Containerization | p | |
Service Mesh | p | |
Feature Flags | p | feature flag |
Canary Releases | p | canary deployment, canary deployments |
A/B Testing | p | |
TDD | p | test-driven development |
Unit Testing | p | unit tests |
Integration Testing | p | integration tests |
Property-Based Testing | p | property-based tests |
Static Analysis | p | |
Code Review | p | code reviews |
Mentoring | p | mentorship, mentor, mentors, mentored |
Technical Leadership | p | |
Agile | p | |
Scrum | p | |
Kanban | p | | Kanban
Payments | p | payment, payment processing, payment systems |
Billing | p | |
Reconciliation | p | |
Fintech | p | |
Fraud Detection | p | |
PCI DSS | p | pci-dss |
SOC 2 | p | soc2 |
GDPR | p | |
HIPAA | p | |
KYC | p | |
AML | p | | AML
Cryptography | p | |
Encryption | p | |
Networking | p | |
Embedded Systems | p | |
Accessibility | p | a11y |
Threat Modeling | p | threat modelling |
Capacity Planning | p | |
Machine Learning | p | | ML
Deep Learning | p | |
NLP | p | natural language processing |
Computer Vision | p | |
LLM | p | llms, large language models | LLM
RAG | p | retrieval-augmented generation | RAG
MLOps | p | |
Generative AI | p | genai |
Data Structures | p | |
Algorithms | p | |
Object-Oriented Design | p | object-oriented programming | OOP
Google | c | |
Alphabet | c | | Alphabet
Amazon | c | |
Microsoft | c | |
Apple | c | | Apple
Meta | c | | Meta
Facebook | c | |
Netflix | c | |
Stripe | c | | Stripe
Square | c | | Square
Block | c | | Block
PayPal | c | |
Adyen | c | |
Visa | c | | Visa
Mastercard | c | |
American Express | c | amex |
Shopify | c | |
Uber | c | |
Lyft | c | |
Airbnb | c | |
DoorDash | c | |
Instacart | c | |
Coinbase | c | |
Robinhood | c | |
Plaid | c | | Plaid
Brex | c | |
Ramp | c | | Ramp
Chime | c | | Chime
Revolut | c | |
Monzo | c | |
Klarna | c | |
Affirm | c | | Affirm
Wise | c | | Wise
IBM | c | |
Intel | c | | Intel
NVIDIA | c | |
AMD | c | | AMD
Cisco | c | |
Adobe | c | |
Twitter | c | |
LinkedIn | c | |
Snap | c | | Snap
Pinterest | c | |
Reddit | c | |
Spotify | c | |
Dropbox | c | |
Slack | c | | Slack
Atlassian | c | |
Twilio | c | |
Palantir | c | |
Tesla | c | |
SpaceX | c | |
ByteDance | c | |
TikTok | c | |
Alibaba | c | |
Tencent | c | |
Baidu | c | |
Samsung | c | |
Bloomberg | c | |
McKinsey | c | |
Deloitte | c | |
Accenture | c | |
Walmart | c | |
Target | c | | Target
JPMorgan | c | jp morgan, jpmorgan chase |
Goldman Sachs | c | |
Morgan Stanley | c | |
Citadel | c | | Citadel
Jane Street | c | |
Two Sigma | c | |
OpenAI | c | |
Anthropic | c | |
"""

# Case-sensitive names that are also everyday English: written in lower case they are a word,
# not a claim ("guard rails", "spark ideas", "react to incidents", "ramp up", "visa sponsorship").
_COMMON_WORDS_TEXT = """
    block spring react swift spark helm rails node express excel target square temporal beam
    hive raft chef puppet envoy consul nomad maven oracle sentry jest confluence aurora spanner
    celery thrift pinot druid pulsar jaeger postman looker kanban meta visa chime ramp wise snap
    slack affirm intel groovy dart bash flask storybook selenium cypress playwright flutter sass
    ruby julia perl lambda alphabet apple citadel
    """
_COMMON_WORDS = frozenset(_COMMON_WORDS_TEXT.split())
# Words that, right after a sentence-initial ambiguous name in a JD, show it is the technology.
_TECH_CONTEXT_TEXT = """
    service services code codebase developer developers engineer engineers experience language
    languages programming backend frontend microservices app apps application applications
    component components framework frameworks library libraries stack api apis sdk expertise
    knowledge skills proficiency development ecosystem module modules project projects cluster
    clusters job jobs pipeline pipelines chart charts function functions is are and or plus
    """
_TECH_CONTEXT = frozenset(_TECH_CONTEXT_TEXT.split())


@dataclass(frozen=True)
class Term:
    """A lexicon entry: canonical name, kind and the compiled matcher of all its forms."""

    canonical: str
    kind: TermKind
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class LexiconMatch:
    """One occurrence of a lexicon term in a text."""

    canonical: str
    kind: TermKind
    start: int
    end: int
    surface: str


def _form_regex(form: str) -> str:
    out: list[str] = []
    for ch in form:
        if ch == " ":
            out.append(r"[\s-]+")
        elif ch == "-":
            out.append(r"[\s-]?")
        elif ch == "/":
            out.append(r"\s*/\s*")
        else:
            out.append(re.escape(ch))
    return "".join(out)


_CS_WORDS: dict[str, str] = {}  # lower-cased single-word case-sensitive alias → canonical


def _build_lexicon() -> tuple[Term, ...]:
    terms: list[Term] = []
    for row in _TABLE.strip().splitlines():
        canonical, kind_code, ci_col, cs_col = (c.strip() for c in row.split("|"))
        ci = [a.strip() for a in ci_col.split(",") if a.strip()]
        cs = [a.strip() for a in cs_col.split(",") if a.strip()]
        kind = _KINDS[kind_code]
        for alias in cs:
            if (
                alias.isalpha()
                and alias[0].isupper()
                and alias[1:].islower()
                and kind != "practice"
            ):
                _CS_WORDS[alias.lower()] = canonical
        if canonical not in cs:
            ci.insert(0, canonical)
        parts: list[str] = []
        if ci:
            forms = sorted({_form_regex(f) for f in ci}, key=len, reverse=True)
            parts.append(f"(?i:{'|'.join(forms)})")
        parts.extend(_form_regex(f) for f in sorted(cs, key=len, reverse=True))
        guard = r"(?!-(?:to|live|getter|ahead)\b)" if canonical == "Go" else ""
        pattern = re.compile(rf"(?<![^\W_.])(?:{'|'.join(parts)}){guard}(?![^\W_]|\+|#|\.[^\W_])")
        terms.append(Term(canonical, kind, pattern))
    return tuple(terms)


LEXICON: tuple[Term, ...] = _build_lexicon()
_BY_NAME: dict[str, Term] = {t.canonical.lower(): t for t in LEXICON}

_JD_STOPWORDS_TEXT = """
    about applicants apply benefits bonus candidate candidates company compensation culture degree
    dental eeo employer employment engineer engineering engineers equal experience full-time
    hybrid inc insurance job junior lead level llc location ltd manager medical mid mission
    nice office onsite opportunity our part-time people plus preferred principal pto
    qualifications remote required requirements responsibilities role salary senior skills
    software staff team teams united states us usa values vision we what who why you your years
    strong excellent ability knowledge familiarity proficiency understanding product products
    customer customers platform world global bachelor bachelor's master master's bs ms ba phd
    computer science monday tuesday wednesday thursday friday saturday sunday january february
    march april may june july august september october november december new york san francisco
    seattle austin london hiring interview interviews visa sponsorship
    """
_JD_STOPWORDS = frozenset(_JD_STOPWORDS_TEXT.split())


@lru_cache(maxsize=1024)
def _match_terms_cached(text: str) -> tuple[LexiconMatch, ...]:
    raw: list[LexiconMatch] = []
    for term in LEXICON:
        for m in term.pattern.finditer(text):
            raw.append(LexiconMatch(term.canonical, term.kind, m.start(), m.end(), m.group()))
    raw.sort(key=lambda x: (x.start, -(x.end - x.start)))
    out: list[LexiconMatch] = []
    last_end = -1
    for match in raw:  # keep the longest match at each position ("Spring Boot" over "Spring")
        if match.start >= last_end:
            out.append(match)
            last_end = match.end
    return tuple(out)


def match_terms(text: str) -> list[LexiconMatch]:
    """Return non-overlapping lexicon matches in ``text`` (longest match wins), in order."""
    return list(_match_terms_cached(text))


def lowercase_brand(word: str) -> str | None:
    """Canonical name when lower-case ``word`` spells a case-sensitive tech / company name.

    ``"rust"`` → ``"Rust"``, ``"stripe"`` → ``"Stripe"``; everyday words that double as names
    (``"spark"``, ``"block"``, ``"rails"`` …) and words under 4 letters (``"go"``) → ``None``.
    """
    if len(word) < 4 or not word.isalpha() or not word.islower() or word in _COMMON_WORDS:
        return None
    return _CS_WORDS.get(word)


def _jd_match_counts(jd_text: str, match: LexiconMatch) -> bool:
    """False for an ambiguous name opening a JD sentence without a tech word after it."""
    surface = match.surface
    if surface.lower() not in _CS_WORDS or not surface.istitle() or not surface.isalpha():
        return True
    if not _is_initial(jd_text, match.start):
        return True
    follow = re.match(r"\s*([,/(]|[^\W\d_]+)", jd_text[match.end :])
    return follow is not None and (follow[1] in ",/(" or follow[1].lower() in _TECH_CONTEXT)


def canonical_term(text: str) -> str | None:
    """Return the canonical lexicon name when the whole of ``text`` is a known term or alias."""
    stripped = text.strip()
    matches = match_terms(stripped)
    if len(matches) == 1 and matches[0].start == 0 and matches[0].end == len(stripped):
        return matches[0].canonical
    return None


def _contains(keyword: str, text: str) -> bool:
    term = _BY_NAME.get(keyword.lower())
    if term is None:
        canonical = canonical_term(keyword)
        term = _BY_NAME.get(canonical.lower()) if canonical else None
    if term is not None:
        return any(m.canonical == term.canonical for m in match_terms(text))
    pattern = rf"(?<![^\W_]){_form_regex(keyword)}(?![^\W_])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _count(phrase: str, text: str) -> int:
    return len(re.findall(rf"(?<![^\W_]){re.escape(phrase)}(?![^\W_])", text))


def extract_keywords(
    jd_text: str, *, extra: Sequence[str] = (), exclude: Sequence[str] = ()
) -> list[str]:
    """Return the JD's hard-skill keywords, most frequent first.

    Lexicon terms are returned under their canonical name (``k8s`` → ``Kubernetes``); company
    names are skipped, and an ambiguous name opening a sentence needs a tech word after it
    ("Go above and beyond" does not count, "Go services" does). JD-specific capitalised terms
    count when they occur at least twice and are not job-ad boilerplate.
    ``extra`` keywords are appended (canonicalised); ``exclude`` removes terms such as the
    company's own name. The JD is untrusted data: it is only scanned, never interpreted.
    """
    counts: dict[str, int] = {}
    first: dict[str, int] = {}
    for match in match_terms(jd_text):
        if match.kind == "company" or not _jd_match_counts(jd_text, match):
            continue
        counts[match.canonical] = counts.get(match.canonical, 0) + 1
        first.setdefault(match.canonical, match.start)
    known = {c.lower() for c in counts}
    for phrase in extract_proper_nouns(jd_text):
        words = [w.lower() for w in re.split(r"[\s/-]+", phrase) if w]
        if (
            phrase.lower() in known
            or canonical_term(phrase) is not None
            or match_terms(phrase)
            or all(w in _JD_STOPWORDS or w in GENERIC_WORDS for w in words)
            or len(phrase) < 2
        ):
            continue
        n = _count(phrase, jd_text)
        if n >= 2:
            counts[phrase] = n
            first[phrase] = jd_text.find(phrase)
            known.add(phrase.lower())
    ordered = sorted(counts, key=lambda k: (-counts[k], first[k]))
    for kw in extra:
        name = canonical_term(kw) or kw.strip()
        if name and name.lower() not in {o.lower() for o in ordered}:
            ordered.append(name)
    excluded = {e.strip().lower() for e in exclude if e.strip()}
    return [k for k in ordered if k.lower() not in excluded]


def _md_text(keyword: str) -> str:
    """One keyword as safe note text: a single line with no HTML comments or tags.

    Keywords can come from the (untrusted) JD, and the table sits between ``landed:ats``
    comment markers that a stray ``<!--`` / ``-->`` would break.
    """
    return single_line(keyword).replace("<", "&lt;").replace(">", "&gt;")


def _md_cell(keyword: str) -> str:
    """:func:`_md_text` for a table cell (``|`` escaped)."""
    return _md_text(keyword).replace("|", "\\|")


class AtsRow(BaseModel):
    """Whether one keyword appears before (master) and after (tailored)."""

    keyword: str
    before: bool
    after: bool


class AtsReport(BaseModel):
    """Keyword coverage of the master text vs. the tailored text (coverage = fraction 0–1).

    ``lost`` are the keywords the master has and the tailored résumé dropped (coverage falls).
    """

    keywords: list[str] = Field(default_factory=list)
    rows: list[AtsRow] = Field(default_factory=list)
    coverage_before: float = 0.0
    coverage_after: float = 0.0
    added: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    lost: list[str] = Field(default_factory=list)

    @property
    def coverage_text(self) -> str:
        """``69% → 62%`` (:func:`format_pct`, the one formatter of every coverage figure)."""
        return f"{format_pct(self.coverage_before)} → {format_pct(self.coverage_after)}"

    @property
    def dropped(self) -> bool:
        """Whether the tailored résumé covers fewer keywords than the master."""
        return format_pct(self.coverage_after) != format_pct(self.coverage_before) and (
            self.coverage_after < self.coverage_before
        )

    def drop_warning(self) -> str | None:
        """The ``!`` line for a coverage drop (None when coverage did not fall)."""
        if not self.dropped:
            return None
        lost = "、".join(_md_text(k) for k in self.lost)
        return f"ATS 关键词覆盖率下降：{self.coverage_text}" + (
            f"（定制后少了 {lost}）" if lost else ""
        )

    def to_markdown(self) -> str:
        """Render the Before → After table for the job note's 匹配度诊断 (Chinese)."""
        if not self.keywords:
            return "没有可对比的 ATS 关键词：JD 里没有识别出技术或技能关键词。\n"
        lines = [
            f"**覆盖率 {self.coverage_text}**"
            f"（共 {len(self.keywords)} 个关键词，新增 {len(self.added)} 个，"
            f"仍缺 {len(self.missing)} 个）",
            "",
            "| 关键词 | 母版 | 定制后 |",
            "| :--- | :---: | :---: |",
        ]
        for row in self.rows:
            lines.append(f"| {_md_cell(row.keyword)} | {_mark(row.before)} | {_mark(row.after)} |")
        lines.append("")
        if self.added:
            lines.append(f"新增：{'、'.join(_md_text(k) for k in self.added)}")
        if self.missing:
            lines.append(
                f"仍缺：{'、'.join(_md_text(k) for k in self.missing)}"
                "（母版里没有的技能不要硬加，可以在 Cover Letter 里说明）"
            )
        warning = self.drop_warning()
        if warning:
            lines.append(
                f"! {warning}：把这些关键词所在要点的 priority 调成 1，或换回含有它们的要点。"
            )
        return "\n".join(lines) + "\n"


def format_pct(value: float) -> str:
    """A coverage fraction as a whole percentage, half rounded up: 0.625 → ``63%``.

    Every coverage figure (terminal, job note, JSON consumers) goes through this one function,
    so ``resume build`` and ``resume ats`` never show different numbers for the same résumé.
    """
    percent = (Decimal(repr(value)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return f"{percent}%"


def _mark(flag: bool) -> str:
    return "✓" if flag else "✗"


def ats_report(keywords: Sequence[str], before_text: str, after_text: str) -> AtsReport:
    """Compare keyword coverage of ``before_text`` (master) and ``after_text`` (tailored).

    Keywords are de-duplicated case-insensitively; lexicon keywords match any alias.
    """
    unique: list[str] = []
    seen: set[str] = set()
    for kw in keywords:
        name = kw.strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            unique.append(name)
    rows = [
        AtsRow(keyword=k, before=_contains(k, before_text), after=_contains(k, after_text))
        for k in unique
    ]
    total = len(rows)
    return AtsReport(
        keywords=unique,
        rows=rows,
        coverage_before=sum(r.before for r in rows) / total if total else 0.0,
        coverage_after=sum(r.after for r in rows) / total if total else 0.0,
        added=[r.keyword for r in rows if r.after and not r.before],
        missing=[r.keyword for r in rows if not r.after],
        lost=[r.keyword for r in rows if r.before and not r.after],
    )
