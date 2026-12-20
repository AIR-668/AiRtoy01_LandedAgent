# Library API cheat-sheet (verified 2026-12-19)

Method: installed every package into a scratch venv (`/tmp/libprobe/.venv`, CPython 3.12.16, macOS arm64, via `uv`) and read the installed source / ran `inspect.signature` / ran small probes. Source paths below are relative to `.venv/lib/python3.12/site-packages/`. No service was called (no API keys). Things I could not run are marked **UNVERIFIED**.

Install set resolved cleanly together (one venv): python-jobspy 1.5.0, browser-use 1.0.12, crawl4ai 0.9.6, weasyprint 70.0, openai 3.74.1, google-api-python-client 2.204.1, google-auth-oauthlib 1.6.0, playwright 1.66.1, pypdf 7.4.1, pypdfium2 5.15.2, openpyxl 3.1.5, python-frontmatter 1.3.0, typer 0.29.5, rich 15.0.0, pydantic-settings 2.16.4, tenacity 9.2.1 (9.1.4 first, then upgraded in place fine), httpx 0.29.0, tavily-python 0.8.5, exa-py 2.31.0, pre-commit 4.7.0. Python floor: browser-use >=3.11, typer >=3.11, pydantic-settings >=3.11, others >=3.10 => **use Python >=3.11 (3.12 recommended)**.

---------------------------------------------------------------------------

## 1. python-jobspy 1.5.0
Import: `from jobspy import scrape_jobs`. Requires-Python >=3.10. Deps: beautifulsoup4, curl_cffi, markdownify, pandas>=2.1.2 (pulls numpy), pydantic, requests. **Yes, it pulls pandas + numpy (~65 MB)**; with pandas 3.1.2 / numpy 2.5.5 it imports fine. Sources: `jobspy/__init__.py`, `jobspy/model.py`.

```python
scrape_jobs(
    site_name: str | Site | Iterable[str|Site] | None = None,   # None => all sites except google
    search_term: str | None = None,
    google_search_term: str | None = None,      # only used by site "google"
    location: str | None = None,
    distance: int | None = 50,                  # miles
    is_remote: bool | None = False,
    job_type: str | JobType | None = None,      # fulltime|parttime|contract|temporary|internship|perdiem|other|volunteer
    easy_apply: bool | None = None,
    results_wanted: int | None = 15,            # per site; ge=1
    country_indeed: str | Country | None = "usa",   # lowercase country names, e.g. "usa","canada","uk" ("us" also resolves to USA)
    proxies: str | Iterable[str] | None = None, # "user:pass@host:port" strings, rotated
    ca_cert: str | Path | None = None,
    description_format: str | DescriptionFormat | None = "markdown",  # markdown|html|plain
    linkedin_fetch_description: bool | None = False,   # DEPRECATED since 1.2.0 (DeprecationWarning), removed in 2.0
    linkedin_company_ids: Iterable[int] | None = None,
    offset: int | None = 0,
    hours_old: int | None = None,               # ge=0
    enforce_annual_salary: bool | None = False,
    verbose: int | None = 1,                    # 0..2 (None disables logging config)
    user_agent: str | None = None,
    fetch_description: bool | None = False,     # NEW: replaces linkedin_fetch_description (fetch full description)
) -> pandas.DataFrame
```
Site names (enum `Site`, string values): `linkedin, indeed, zip_recruiter, glassdoor, google, bayt, naukri, bdjobs, hellowork, seek`. Note `google` is excluded from the default list; `zip_recruiter` has an underscore.

Return: `pd.DataFrame`, columns exactly `list(JobPost.model_fields)`:
`id, site, job_url, job_url_direct, title, company, location, date_posted, job_type, salary_source, interval, min_amount, max_amount, currency, is_remote, job_level, job_function, listing_type, emails, description, company_industry, company_url, company_logo, company_url_direct, company_addresses, company_num_employees, company_revenue, company_description, skills, experience_range, company_rating, company_reviews_count, vacancy_count, work_from_home_type`.
`location` is flattened to a display string; list fields (`job_type`, `emails`, `skills`) are comma-joined strings; `date_posted` is a `datetime.date`. Rows sorted by `site`, `date_posted desc`. Empty result => empty frame with typed columns.

```python
from jobspy import scrape_jobs
df = scrape_jobs(site_name=["indeed", "linkedin"], search_term="data engineer",
                 location="Austin, TX", results_wanted=30, hours_old=72,
                 is_remote=False, country_indeed="usa", fetch_description=True, verbose=0)
for err_site, msg in df.attrs["errors"].items(): ...    # per-site failures land here
records = df.where(df.notna(), None).to_dict("records")  # NaN -> None before JSON/pydantic
```
Gotchas:
- **Scrape failures do not raise.** Each site's error/warning is stored in `df.attrs["errors"]` / `df.attrs["warnings"]` (`{site: str}` / `{site: [str]}`); an unreachable/blocked site just yields 0 rows. Only invalid args raise `ValueError` ("Invalid hours_old: ..."). `df.attrs` is lost on most pandas ops (copy it first).
- Unsupported combos are warned + ignored (e.g. glassdoor skips unsupported `country_indeed`, indeed ignores some `job_type`).
- Sites run in a ThreadPoolExecutor, one per site, concurrently.
- `df` holds NaN (not None) for missing values; `min_amount/max_amount/company_rating` are float.
- CLI entry points installed: `jobspy`, `mcp-jobspy` (MCP extra). Not needed.
- Live scraping not run (network to job boards out of scope) - field availability per site is **UNVERIFIED**.

---------------------------------------------------------------------------

## 2. browser-use 1.0.12  (**complete rewrite vs 0.x**)
Requires-Python `>=3.11,<4`. Hard-pinned deps: `browser-harness==0.1.16`, `pydantic-ai-slim[anthropic,google,openai]==2.66.0`, `pydantic==2.14.3`, `mcp==2.3.0`, `google-genai==2.34.0`, `pillow==13.0.0`, `python-dotenv==1.2.4`, `genai-prices`, `idna==3.20`, `uuid7`. **Exact `pydantic==2.14.3` pin: other libs must be compatible; keep browser-use in its own venv/extra if a conflict appears.** It does **not** depend on Playwright and **not** on LangChain. Sources: `browser_use/__init__.py`, `agent/service.py`, `browser/browser.py`, `tools.py`, `agent/prompt.py`, `agent/views.py`, `llm/__init__.py`, `legacy.py`.

Architecture (important): 1.0 is a "web coding agent". The model writes **Python cells** run in a persistent REPL with browser-harness helpers over **raw CDP** (browser-harness daemon; `cdp-use` is installed as a transitive dep of browser-harness). There is no DOM/Page/Element API, no `BrowserSession`, no `BrowserProfile`, no `Controller` actions, no `available_file_paths`, no step callbacks. Accessing a removed 0.x name raises a descriptive error (`browser_use/legacy.py`).

Public imports: `from browser_use import Agent, Browser, Tools, Controller (=Tools alias), ActionResult, ChatOpenAI, ChatAnthropic, ChatGoogle, ChatBrowserUse, AgentHistoryList`.

### Connect to an existing Chrome via CDP
```python
Browser(kind=None, *, profile=None, headless=None, user_data_dir=None, executable_path=None, local=False,
        use_cloud=None, cdp_url: str|None=None, keep_alive=False, cloud_*..., allowed_domains: list[str]|None=None,
        prohibited_domains: list[str]|None=None, block_ip_addresses=False)
```
- `Browser(cdp_url="http://127.0.0.1:9222")` => kind `'cdp'` (verified: instantiates, `kind=='cdp'`). Accepts `http://host:port` (resolved to the ws URL via `/json/version`, `_ws_url`) or a `ws://` URL. Pass exactly one of `kind` / `local` / `cdp_url`.
- Other kinds: `Browser()` = **Browser Use Cloud browser (default! needs BU API key)**; `Browser('chromium')` = fresh local temp-profile Chrome; `Browser('chrome')` = attach to your open Chrome via shared daemon; `Browser('chrome', profile='Work')` = copy of a profile.
- With `cdp_url`, if exactly one non-blank page is open the daemon attaches that page (and closes its own blank tab) - designed so a Playwright-prepared page is what the agent sees (`browser.py::_attach_open_page`). If several pages are open, the agent chooses via `list_tabs()`.
- `Agent.run()` stops the browser at the end unless `keep_alive=True`; for `cdp_url` the stop shuts down the harness daemon only (`_stop_now` kills the daemon/watchdog, `LocalBrowser.stop()` only runs for Chrome it launched) - it does not kill your Chrome. Use `keep_alive=True` anyway if you reuse it.
- `allowed_domains=["*.greenhouse.io", ...]`, `prohibited_domains`, `block_ip_addresses` restrict navigation (enforced browser-level via a guard). Replaces per-action `domains`.
- Headers on the CDP handshake: **not supported** (`REMOVED['headers']`).
- Chrome 136+ refuses `--remote-debugging-port` on the default profile dir: launch Chrome with a non-default `--user-data-dir`.

### Agent
```python
Agent(task: str, llm=None, *, browser: Browser|None=None, tools: Tools|None=None, output_model_schema=None,
      sensitive_data: dict|None=None, extend_system_message: str|None=None, reasoning: None|'low'|'medium'|'high'=None,
      mode=None, workspace: str|Path|None=None, web_search=False, max_context_chars=None,
      highlight_actions=True, judge=True, judge_context=None)
await agent.run(max_steps: int = 100, timeout: float = 1700) -> AgentHistoryList
agent.run_sync(max_steps=100, timeout=1700)     # raises if called inside a running event loop
agent.add_new_task("follow up")                  # next run() continues the conversation
```
- `max_steps` goes to `run()`, NOT `Agent()` (passing it to `Agent(...)` raises TypeError). Steps = model requests; the last one is a delivery-only turn.
- `llm=None` => `ChatBrowserUse('bu-4.0')` (a paid cloud gateway!). Always pass `llm`. `browser=None` => cloud `Browser()`. Always pass both.
- **`judge=True` default issues an extra LLM request after every run; set `judge=False` to save cost.**
- LangChain models are rejected (`TypeError`). Accepted: `browser_use.ChatOpenAI/ChatAnthropic/ChatGoogle/ChatBrowserUse`, a pydantic-ai `Model`, or a string like `'openai:gpt-6-luna'`.
- Result `AgentHistoryList` fields: `status` ('completed'|'timeout'|'max_steps'|'error'), `text`, `output`, `steps`, `duration_s`, `usage` (`{'input','output','cache_read','cache_write','requests'}`), `cost_usd` (None if price unknown), `partial`, `error`, `messages`, `success`, `downloads`, `judgement`. Methods `final_result()` (None unless completed), `structured_output`, `is_done()`, `is_successful()`, `errors()`, `number_of_steps()`.
- Structured output: `Agent(..., output_model_schema=MyPydanticModel)` then `result.structured_output`.

### OpenAI model
```python
from browser_use import ChatOpenAI
llm = ChatOpenAI("gpt-6-luna", api_key=os.environ["OPENAI_API_KEY"], temperature=None, reasoning_effort=None, base_url=None)
# or llm="openai:gpt-6-luna" (reads OPENAI_API_KEY)
```
`ChatOpenAI(model, *, api_key, base_url, temperature, reasoning_effort, **kwargs)`; `api_key` may be `SecretStr`. Model choice for a coding/vision agent: a mini/nano model may be weak at long agentic loops - **UNVERIFIED** quality; cost per run unknown.

### Files to upload
No `available_file_paths`. Put the file in the agent workspace and reference its absolute path in the task. The model uses the REPL helper `upload_file(selector, path)` (CDP). There is **no file allowlist** - the agent runs Python as your user (the docs say: use a container/VM for untrusted tasks).
```python
Agent("... upload /abs/ws/resume.pdf to the resume file input ...", llm=llm, browser=browser, workspace="/abs/ws")
```
Downloads land in `<workspace>/downloads` (`result.downloads`).

### Custom tools (replaces Controller/registry actions)
```python
tools = Tools()
@tools.action("Ask the human a yes/no question and return the answer")   # parentheses REQUIRED
def ask_human(question: str) -> str: ...                                  # plain sync/async fn; typed args become the schema
Agent(..., tools=tools)
```
Actions cannot receive `browser_session/page/context/...` (raises). They only get what the model passes; names `python, finish, finish_from_repl` reserved; `@tools.action(domains=...)`, `param_model` quirks removed. Returned `ActionResult(extracted_content=..., error=...)` still works; `is_done/success/images/attachments` fields are rejected.

### Page / JS / screenshot
Only inside the model's REPL (helpers, synchronous): `new_tab(url)`, `goto_url`, `wait_for_load`, `page_info()`, `list_tabs()`, `switch_tab`, `js(expression)`, `cdp('Domain.method', **params)`, `click_at_xy`, `type_text`, `press_key`, `scroll`, `screenshot()`, `wait_for_element`, `upload_file`, `http_get`, `checkpoint(...)`, `finish(result=...)`. There is no `agent.browser.get_current_page()`; from your own code, get the page/screenshot via **Playwright attached separately** (below) or `browser.screenshot`-like private helpers (**UNVERIFIED/private**).

### Stopping before final submit
There is **no pre-action hook, step callback, or should_stop callback** (all in `REMOVED`). Options, strongest first:
1. **Hard guard outside the agent**: attach Playwright to the same Chrome and `context.route("**/*", ...)` / `add_init_script` to block/`preventDefault` the final submit (e.g. abort the POST to the application endpoint, intercept `submit` events and button clicks). Works because CDP allows several clients. Interplay with browser-harness is **UNVERIFIED** (not run - needs a real Chrome).
2. Task text + `extend_system_message` ("never click Submit/Apply; stop at the review page and call finish").  Cooperative only.
3. `await agent.run(max_steps=N, timeout=S)` bounds work; hard cancel: `t = asyncio.create_task(agent.run()); t.cancel()` (raises `CancelledError`, per `_CANCEL` note in `agent/service.py`).
4. Custom tool as a gate (`request_final_submit_approval`) the prompt says must be called first; cooperative only.
5. `Browser(allowed_domains=[...])` limits where it can navigate.

### Playwright + browser-use on the same Chrome
browser-use does not use Playwright; both are just CDP clients of one Chrome (`--remote-debugging-port=9222`). Start Playwright first (`chromium.connect_over_cdp("http://127.0.0.1:9222")`), add init scripts on the existing context, keep the Playwright connection open while the agent runs (init scripts/routes disappear when it disconnects), then run the agent with `Browser(cdp_url=..., keep_alive=True)`. **UNVERIFIED end to end.**

```python
import asyncio, os
from browser_use import Agent, Browser, ChatOpenAI, Tools
async def main():
    browser = Browser(cdp_url="http://127.0.0.1:9222", keep_alive=True, allowed_domains=["*.example.com"])
    agent = Agent("Open the page, fill the form, DO NOT submit; finish when at the review step.",
                  llm=ChatOpenAI("gpt-6-luna"), browser=browser, workspace="/abs/ws", judge=False)
    res = await agent.run(max_steps=40, timeout=600)
    print(res.status, res.final_result(), res.usage, res.cost_usd)
    await browser.stop()
asyncio.run(main())
```
Gotchas: telemetry (`ANONYMIZED_TELEMETRY=false` to disable); `BROWSER_USE_HEADLESS`/`BROWSER_USE_ALLOWED_DOMAINS` env vars are not read / raise; `load_env()` reads `.env` on import; two Agents cannot share one Browser concurrently.

---------------------------------------------------------------------------

## 3. crawl4ai 0.9.6
Requires-Python >=3.10; deps include playwright>=1.64.1, playwright-stealth, pillow, pydantic, litellm fork (`unclecode-litellm`). Sources: `crawl4ai/__init__.py`, `crawl4ai/async_configs.py`, `crawl4ai/models.py`.
Setup: `crawl4ai-setup` (installs Playwright Chromium; **it ignores `--help` and starts the download immediately**), `crawl4ai-doctor` to check; also `crawl4ai-download-models`. Note: the Playwright browser build must match the installed playwright version (1.66.1 => chromium build 1260), so `playwright install chromium` is also needed if you use plain Playwright.

```python
from crawl4ai import (AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode,
                      DefaultMarkdownGenerator, PruningContentFilter)
AsyncWebCrawler.arun(url: str, config: CrawlerRunConfig = None, **kwargs) -> CrawlResultContainer   # list-like; attrs delegate to first item
BrowserConfig(browser_type='chromium', headless=True, cdp_url=None, user_agent=..., viewport_width=1080, viewport_height=600,
              proxy_config=None, text_mode=False, init_scripts=None, verbose=True, enable_stealth=False, ...)
CrawlerRunConfig(word_count_threshold=1, markdown_generator=DefaultMarkdownGenerator(), cache_mode=CacheMode.BYPASS,  # default is BYPASS
                 wait_until=..., page_timeout=..., wait_for=None, js_code=None, delay_before_return_html=..., scan_full_page=False,
                 remove_overlay_elements=False, screenshot=False, excluded_tags=None, css_selector=None, check_robots_txt=False,
                 exclude_external_links=False, stream=False, verbose=True, ...)
CacheMode: ENABLED, DISABLED, READ_ONLY, WRITE_ONLY, BYPASS
PruningContentFilter(user_query=None, min_word_threshold=None, threshold_type='fixed', threshold=0.48)
DefaultMarkdownGenerator(content_filter=None, options=None, content_source='cleaned_html')
```
`CrawlResult` fields: `url, html, fit_html, success, cleaned_html, media, links, downloaded_files, js_execution_result, screenshot, pdf, mhtml, extracted_content, metadata, error_message, session_id, response_headers, status_code, ssl_certificate, redirected_url, redirected_status_code, network_requests, console_messages, tables, ...`.
`result.markdown` is a str-compatible `StringCompatibleMarkdown` wrapping `MarkdownGenerationResult(raw_markdown, markdown_with_citations, references_markdown, fit_markdown, fit_html)`. `str(result.markdown)` == raw markdown; `fit_markdown` is only populated when the generator has a `content_filter`.

```python
async def fetch(url: str) -> str:
    bc = BrowserConfig(headless=True, verbose=False)
    rc = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=30000, verbose=False,
        markdown_generator=DefaultMarkdownGenerator(content_filter=PruningContentFilter(threshold=0.48, threshold_type="fixed")))
    async with AsyncWebCrawler(config=bc) as crawler:
        res = await crawler.arun(url=url, config=rc)
        if not res.success: raise RuntimeError(res.error_message)
        return res.markdown.fit_markdown or res.markdown.raw_markdown
```
Gotchas: `arun` does not raise on HTTP/navigation failure - check `res.success`/`res.status_code`; async only; sets default UA to a Linux Chrome string; prints noisy logs unless `verbose=False`. Not executed (browser build 1260 not installed here) - **UNVERIFIED at runtime**, signatures verified.

Safety-relevant defaults and hooks (verified 2026-12-19 in the installed source, `async_configs.py`, `async_crawler_strategy.py`, `browser_manager.py`):
- `BrowserConfig(java_script_enabled=True, ignore_https_errors=True, text_mode=False, ...)`: **JavaScript is on and TLS errors are ignored by default** - Landed passes `java_script_enabled=False, ignore_https_errors=False, text_mode=True`. `text_mode=True` makes `BrowserManager` add `context.route("**/*.{ext}", lambda route: route.abort())` for static file extensions (images, fonts…) when it creates the context.
- `CrawlerRunConfig(exclude_all_images=False, remove_forms=False, ...)`: both off by default; they only change what is kept in the extracted HTML / Markdown, not what the browser loads.
- Hooks: `crawler.crawler_strategy.set_hook(name, fn)` (`AsyncPlaywrightCrawlerStrategy.set_hook`, `ValueError` for an unknown name). Names: `on_browser_created`, `on_page_context_created`, `on_user_agent_updated`, `on_execution_started`, `on_execution_ended`, `before_goto`, `after_goto`, `before_return_html`, `before_retrieve_html`. `on_page_context_created` is awaited as `hook(page, context=context, config=config)` (sync or async) after the page is created and before `goto`, on every `arun`; its return value is ignored there.
- Playwright (1.66.1) `BrowserContext.route(url, handler, *, times=None)`; handler `(route)` or `(route, request)`; `route.request.url`; `await route.abort(error_code=None)` (`"blockedbyclient"` …), `await route.continue_()` (sends the request, **skips other handlers**), `await route.fallback()` (lets earlier-registered handlers run). The most recently registered matching route runs first; a handler only sees the first URL of a redirect chain.
- Redirects (Playwright 1.66.1 `_generated.py`, `Page.route` / `BrowserContext.route` docstring): "The handler will only be called for the first url if the response is a redirect." The later hops of a navigation are sent by the browser **without** passing through the route handler, so a guard on `route` cannot stop them; Landed can only check `CrawlResult.redirected_url` afterwards and drop the content.
- Stage 9 check of the alternatives (installed sources, 2026-12-19; nothing run in a browser, Chromium build 1260 is not installed): (1) `Route.fetch(*, headers=None, max_redirects=None, max_retries=None, method=None, post_data=None, timeout=None, url=None) -> APIResponse` ("Pass `0` to not follow redirects") + `Route.fulfill(*, response=APIResponse, …)` could let a handler see a 3xx before the browser does, but the request is then sent by Playwright's own HTTP client (not the browser: other TLS stack, cookies copied from the context), `url=` "must have same protocol as original one" (an `http` → `https` hop cannot be re-fetched through the same route), and whether the browser routes the hop that follows a *fulfilled* 3xx again is not documented — so every document request would change transport for an unverifiable gain. (2) `page.on("request")` / `Request.redirected_from` only report a hop after it was sent; events cannot abort. (3) crawl4ai's `before_goto` / `after_goto` hooks run around `page.goto` (`async_crawler_strategy.py`), which follows the whole chain inside the browser. None of these is a small, verifiable guard, so Landed keeps the after-the-fact `final_url` check; the remaining risk (a blind GET from the browser to a local address when a public page redirects there, no content kept) is recorded in PROGRESS 已知问题 #14.
- robots.txt (`async_webcrawler.py` `arun`, `utils.py` `RobotsParser.can_fetch`, verified 2026-12-19): with `check_robots_txt=True` (the `CrawlerRunConfig.__init__` keyword in `async_configs.py`, default `False`; **since Stage 9 Landed passes `False`** and checks robots.txt itself, see the next bullet), `arun` first calls `RobotsParser.can_fetch(url, user_agent)`, which GETs `{scheme}://{netloc}/robots.txt` with its **own** `aiohttp.ClientSession(timeout=ClientTimeout(total=2))` and `session.get(robots_url, proxy=proxy_url())` — outside the browser, so outside any Playwright route. aiohttp 3.14.5 `ClientSession.get` defaults to `allow_redirects=True, max_redirects=10` (`aiohttp/client.py`), so that GET follows redirects blind. Any error or non-200 answer fails open (`True` = allowed); rules are cached 7 days in `~/.crawl4ai/robots/robots_cache.db`. A disallowed URL returns `CrawlResult(success=False, status_code=403, error_message="Access denied by robots.txt")`.
- Landed's own robots check (`scraper_intel.RobotsPolicy`, Stage 9): httpx 0.29.0 `Client(timeout=10, follow_redirects=False, trust_env=False)` (aiohttp 3.14.5 `ClientSession(trust_env=False)` is the default crawl4ai had, so no proxy variables are read either), `Client.stream("GET", url, headers=…, follow_redirects=False)`, `Response.has_redirect_location` (True only for 301/302/303/307/308 **with** a `Location` header; `is_redirect` is any 3xx), `Response.iter_bytes()`; `httpx.HTTPError` is the base of `TransportError` / `TimeoutException` / `HTTPStatusError`, `httpx.InvalidURL` is separate. Stdlib `urllib.robotparser` (CPython 3.12, `inspect.getsource`): `RobotFileParser.read()` sets `disallow_all` for 401/403 and `allow_all` for other 4xx (5xx leaves the parser unread, so `can_fetch` returns `False`); `parse(lines)` marks the file read; `can_fetch(useragent, url)` matches a group when its name is a substring of `useragent.split("/")[0].lower()` (a Chrome UA string matches `Mozilla` groups and `*`), first matching rule wins (not longest match). RFC 9309: follow at least 5 redirects (§2.3.1.2), parse at least 500 KiB (§2.5), "unreachable" (5xx, network errors) means disallow (§2.3.1.4). Landed follows a redirect only to the same host over https (every hop through `check_url`), skips the page for 401/403 (deliberately stricter than RFC 9309), 5xx, network errors, other or malformed targets and allows everything for other 4xx. Limits: `Accept-Encoding: identity` and `Response.iter_raw()` (`iter_bytes()` decodes a whole gzip/br chunk at once with no bound: a 16 KiB gzip body peaks at ~45 MiB), a non-identity `Content-Encoding` skips the page; 512 KiB of raw bytes; one 5 s deadline (`time.monotonic`) for the whole site, redirects included, checked before each hop, after the headers and after each chunk. httpx timeouts are per operation (connect / read / write / pool), not total, and the per-request `Client.stream(…, timeout=…)` value is read once per request, so passing the whole time left lets connect + headers + one chunk take about 3× it; Landed passes `httpx.Timeout(remaining / 3)` (it shows up as `request.extensions["timeout"]` = `{"connect", "read", "write", "pool"}`), so a server that stalls every step is cut off within about 4/3 × 5 s. Malformed `Location` values fail in two places: `urljoin` raises `ValueError("Invalid IPv6 URL")` for `http://[`, and httpx itself builds `response.next_request` even with `follow_redirects=False`, so `https://xn--/x` raises `idna.IDNAError` (a `UnicodeError`, i.e. `ValueError`, not an `httpx.HTTPError`) from `stream()`, while `https://[::1` gives `httpx.RemoteProtocolError("Invalid URL in location header")`. In tests, `httpx.Response(content=…)` is read up front (then `iter_raw()` raises `StreamConsumed`); a mock that stands for a real transport passes `stream=httpx.ByteStream(…)`.

---------------------------------------------------------------------------

## 4. weasyprint 70.0
Requires-Python >=3.10. Pure-Python wheel; needs native Pango (+ GObject, Cairo not needed since v53). Sources: `weasyprint/__init__.py`, `weasyprint/document.py`, `weasyprint/text/ffi.py`, `weasyprint/text/fonts.py`.
- **Import-time failure**: `import weasyprint` raises **`OSError: cannot load library 'libgobject-2.0-0' ...`** (cffi `dlopen`) after printing a "WeasyPrint could not import some external libraries" banner. Reproduced here (pango not installed). Catch `OSError` around the import to produce a friendly message. (`ImportError` is NOT what is raised.)
- macOS: `brew install pango` (pulls glib, harfbuzz, fontconfig); on Apple Silicon may need `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib` if python can't find it (the loader tries bare names like `libgobject-2.0-0`/`libgobject-2.0.dylib`). Ubuntu/Debian: `sudo apt-get install -y libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0` (official doc list; `libpangocairo` not needed); add `fonts-dejavu-core` / `fonts-liberation` for glyph coverage. Not runtime-tested here (pango absent) - **UNVERIFIED** package names beyond import error text.
```python
HTML(guess=None, filename=None, url=None, file_obj=None, string=None, encoding=None, base_url=None, url_fetcher=None, media_type='print')
HTML.render(font_config=None, counter_style=None, color_profiles=None, **options) -> Document
HTML.write_pdf(target=None, zoom=1, finisher=None, font_config=None, counter_style=None, color_profiles=None, **options) -> bytes | None
Document.write_pdf(target=None, zoom=1, finisher=None, **options)
from weasyprint import HTML, CSS
from weasyprint.text.fonts import FontConfiguration       # NOT exported at top level in the stable API
```
Page count / geometry: `doc = HTML(string=html, base_url=str(dir)).render(font_config=fc)`; `len(doc.pages)`; `page.width`/`page.height` (CSS px, margin box; Letter = 816x1056). Box tree is only in the private `page._page_box` (`document.py` Page.__init__): children have `position_y`, `height`, `margin_height()`, `element_tag`; walk `.children` recursively to find the bottom-most content y (**private API, UNVERIFIED at runtime**). Safer for "does it fit on 1 page": `len(doc.pages) == 1`, or check page count after render.
```python
fc = FontConfiguration()
css = CSS(string="@font-face{font-family:Inter;src:url(fonts/Inter.ttf)} @page{size:Letter;margin:0.5in}", font_config=fc)
pdf: bytes = HTML(string=html, base_url="templates/").write_pdf(stylesheets=[css], font_config=fc)
```
Gotchas: `base_url` required to resolve relative CSS/fonts/images; `url_fetcher` is now a `URLFetcher` object (class in 70.x); `@page` sizes must be in CSS, there is no `format=` argument; PDF/A/UA via `pdf_variant=` option.

---------------------------------------------------------------------------

## 5. playwright (python) 1.66.1
`from playwright.sync_api import sync_playwright` (sync) / `from playwright.async_api import async_playwright` (async). Do not use sync API inside a running asyncio loop (raises "Sync API inside the asyncio loop") - use async in anything under `asyncio.run` (browser-use, crawl4ai). Browsers: `playwright install chromium` (1.66.1 needs build 1260 - an old cache of 1228 does not work); or `launch(channel="chrome")` to use installed Chrome (verified works). Source: `playwright/sync_api/_generated.py`.
```python
Page.set_content(html, *, timeout=None, wait_until: 'commit'|'domcontentloaded'|'load'|'networkidle'=None)
Page.pdf(*, format=None, width=None, height=None, margin: {'top','right','bottom','left'}=None, print_background=None, landscape=None,
         prefer_css_page_size=None, scale=None, page_ranges=None, display_header_footer=None, header_template=None, footer_template=None,
         outline=None, tagged=None, path=None) -> bytes        # Chromium only; headless only
BrowserType.connect_over_cdp(endpoint_url, *, headers=None, slow_mo=None, timeout=None, is_local=None, no_defaults=None, artifacts_dir=None) -> Browser
BrowserContext.add_init_script(script: str | None = None, *, path=None)   # also Page.add_init_script
Page.set_input_files(selector, files, *, strict=None, timeout=None)       # also Locator.set_input_files(files)
Page.get_by_label(text, *, exact=None) -> Locator
Page.screenshot(*, full_page=None, path=None, type='png'|'jpeg'|'webp', quality=None, clip=None, mask=None, animations=None, scale=None, timeout=None) -> bytes
```
Verified end-to-end here: `launch(channel="chrome")` + `set_content` + `pdf(format="Letter", print_background=True, margin={"top":"0.5in",...})` returned a 1-page 612x792 PDF.
```python
with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9222")      # attaches to existing Chrome
    ctx = b.contexts[0]                                           # default context holds the user's pages
    ctx.add_init_script("window.__landed = true;")                 # applies to NEW documents/navigations, not already-loaded pages
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.get_by_label("Resume").set_input_files("/abs/resume.pdf")
    png = page.screenshot(full_page=True)
    # do NOT b.close() on a CDP-attached browser unless you want to close the user's Chrome; just exit the context manager
```
Gotchas: `Page.pdf` needs print media; `prefer_css_page_size=True` honors `@page`; init scripts live only as long as the connection.

---------------------------------------------------------------------------

## 6. pypdf 7.4.1
```python
from pypdf import PdfReader
r = PdfReader("a.pdf"); n = len(r.pages); pg = r.pages[0]
pg.mediabox          # RectangleObject([0,0,612,792]); .width/.height floats (verified)
pg.extract_text(*args, orientations=(0,90,180,270), space_width=None, visitor_operand_before=None, visitor_operand_after=None,
                visitor_text=None, extraction_mode='plain'|'layout', **kwargs) -> str
visitor_text(text, cm, tm, font_dict, font_size)     # called per text op; cm = CTM list[6], tm = text matrix list[6]
```
y-coordinates: for a PDF made by Chromium/Playwright the CTM flips y, so tm[5] alone is wrong. Verified: for "Hello Résumé" `cm=[0.75,0,0,-0.75,36,756]`, `tm=[1,0,0,-1,8,37]` => true y = `cm[3]*tm[5] + cm[1]*tm[4] + cm[5]` = 728.25 (origin bottom-left). Generic: `y = tm[4]*cm[1] + tm[5]*cm[3] + cm[5]`, `x = tm[4]*cm[0] + tm[5]*cm[2] + cm[4]`.
```python
ys=[]
def v(text, cm, tm, fd, fs):
    if text.strip(): ys.append((text.strip(), tm[4]*cm[0]+tm[5]*cm[2]+cm[4], tm[4]*cm[1]+tm[5]*cm[3]+cm[5], fs))
pg.extract_text(visitor_text=v)
```
Source: `pypdf/_page.py`. (WeasyPrint output has a different CTM - compute with the same formula, never assume.)

## 7. pypdfium2 5.15.2
```python
import pypdfium2 as pdfium
pdf = pdfium.PdfDocument("a.pdf"); len(pdf); page = pdf[0]; page.get_size()  # (612.0, 792.0) points
bitmap = page.render(scale=2)          # -> PdfBitmap (scale 1 = 72 dpi)
bitmap.to_pil().save("p0.png")         # to_pil() REQUIRES Pillow; also bitmap.to_numpy() (needs numpy)
```
Verified: 1224x1584 image at scale=2. Pillow is a runtime dependency only for `to_pil()` (already installed via weasyprint/crawl4ai/browser-use). Requires-Python >=3.6, ships binaries (no system libs). Close with `pdf.close()` or context manager if handling many files.

---------------------------------------------------------------------------

## 8. openai 3.74.1  (**v3 - different HTTP stack and model lineup**)
Requires-Python >=3.10. Deps: `anyio`, **`httpx2>=2.12`** (not httpx!), jiter, pydantic, sniffio, typing-extensions. `http_client=` must be an **`httpx2.Client`**; passing an `httpx.Client` will not be accepted (`openai/_httpx2.py::is_httpx2_sync_client`). Sources: `openai/_client.py`, `openai/resources/responses/`, `openai/types/responses/response_usage.py`, `openai/types/shared/chat_model.py`.

```python
from openai import OpenAI, AsyncOpenAI
client = OpenAI(api_key=None|str|Callable, organization=None, project=None, base_url=None, timeout=NOT_GIVEN, max_retries=2,
                default_headers=None, http_client: httpx2.Client|None=None, on_retry=None, on_call_finished=None, ...)
```
Defaults: `max_retries=2`, timeout `Timeout(connect=5.0, read=600, write=600, pool=600)`. Per-call: `client.with_options(timeout=30, max_retries=1).responses.create(...)` (verified), or `timeout=` kwarg on a call.

(a) Structured output - Responses API is the primary (README uses `client.responses.create(model="gpt-6.2-sol", ...)`):
```python
from pydantic import BaseModel
class Fit(BaseModel):
    score: int
    reasons: list[str]
resp = client.responses.parse(model="gpt-6-luna", instructions="...", input="...", text_format=Fit, max_output_tokens=800)
fit: Fit | None = resp.output_parsed        # ParsedResponse.output_parsed (parsed_response.py); resp.output_text = raw text
```
`responses.parse(*, text_format: type, input, instructions, model, max_output_tokens, temperature?, reasoning?, tools, ...)` (also accepts `parse_as`). Chat Completions is still present: `client.chat.completions.parse(model=..., messages=[...], response_format=Fit)` -> `completion.choices[0].message.parsed`; `completions.create(response_format={"type":"json_schema",...})` also works. **Reasoning-model param restrictions (e.g. `temperature` unsupported on gpt-6/gpt-5 family) are UNVERIFIED** - omit `temperature` unless needed.

(b) Usage:
- Responses: `resp.usage.input_tokens`, `.output_tokens`, `.total_tokens`, `.input_tokens_details.cached_tokens` (+ `.cache_write_tokens`), `.output_tokens_details.reasoning_tokens`. (`usage` can be None on failed/incomplete responses - guard.)
- Chat: `completion.usage.prompt_tokens`, `.completion_tokens`, `.total_tokens`, `.prompt_tokens_details.cached_tokens`, `.completion_tokens_details.reasoning_tokens`.
- Embeddings: `emb.usage.prompt_tokens`, `.total_tokens`.

(c) Embeddings:
```python
e = client.embeddings.create(model="text-embedding-3-small", input=["a","b"], dimensions=None, encoding_format="float")
vecs = [d.embedding for d in e.data]          # list[float], ordered by d.index
```
Literals: `text-embedding-ada-002 | text-embedding-3-small | text-embedding-3-large`.

(e) Exceptions (`openai/_exceptions.py`; all importable from `openai`): `OpenAIError` > `APIError` > {`APIConnectionError` > `APITimeoutError`; `APIStatusError` (has `.status_code`, `.response`, `.request_id`) > `BadRequestError`, `AuthenticationError`, `PermissionDeniedError`, `NotFoundError`, `ConflictError`, `UnprocessableEntityError`, `RateLimitError`, `InternalServerError`}; also `LengthFinishReasonError`, `ContentFilterFinishReasonError` (raised by parse helpers), `APIResponseValidationError`. SDK already retries 408/409/429/5xx/connection errors `max_retries` times with backoff; wrap with tenacity only for extra policy, and do not retry `AuthenticationError`/`BadRequestError`.

Model literals in `ChatModel` (3.74.1): `gpt-6-astra, gpt-6.2-astra, gpt-6.3-astra, gpt-6.1-sol, gpt-6.2-sol, gpt-6-sol, gpt-6.1-terra, gpt-6-luna, gpt-5.6-sol/terra/luna, gpt-5.5, gpt-5.4, gpt-5.4-mini, gpt-5.4-nano, gpt-5.2, gpt-5.1, gpt-5, gpt-5-mini, gpt-5-nano, gpt-4.1, gpt-4.1-mini, gpt-4.1-nano, gpt-4o, gpt-4o-mini, o3, o4-mini, ...` (the `model` param is `str | ChatModel`, so any string is accepted). The tier names are astra (top) > sol > terra? > luna (small).

Pricing, standard tier short-context (<=272K input), per 1M tokens - **verified on https://developers.openai.com/api/docs/pricing (fetched 2026-12-19)**:
| model | input | cached input | output |
|---|---|---|---|
| gpt-6-luna | $0.10 | $0.01 | $0.50 |
| gpt-6-sol | $2.00 | $0.20 | $10.00 |
| gpt-6-astra | $10.00 | $1.00 | $50.00 |
| gpt-5.4-mini | $0.75 | $0.075 | $4.50 |
| gpt-5.4-nano | $0.20 | $0.02 | $1.25 |
| text-embedding-3-small | $0.02 | - | - |
| text-embedding-3-large | $0.13 | - | - |
Long-context (>272K) doubles luna input to $0.20 / output $0.75. Batch is ~50% off (third-party sources; **unverified** on openai.com). gpt-5.6-luna ($0.20/$1.20) is third-party-reported only.
Recommendation: `OPENAI_MODEL_CHEAP=gpt-6-luna`, `OPENAI_MODEL_MAIN=gpt-6-sol` (judgement-heavy tailoring), embeddings `text-embedding-3-small`. Whether luna is good enough for tailoring quality is **UNVERIFIED**.

```python
from openai import OpenAI, RateLimitError, APIStatusError
client = OpenAI(timeout=60, max_retries=3)
resp = client.responses.parse(model="gpt-6-luna", input="...", text_format=Fit)
print(resp.usage.input_tokens, resp.usage.output_tokens)
```

---------------------------------------------------------------------------

## 9. google-api-python-client 2.204.1 + google-auth-oauthlib 1.6.0
```python
from google_auth_oauthlib.flow import InstalledAppFlow          # google_auth_oauthlib/flow.py
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError                     # HttpError > Error > Exception; .resp.status, .error_details

InstalledAppFlow.from_client_secrets_file(client_secrets_file, scopes, **kwargs)
flow.run_local_server(host='localhost', bind_addr=None, port=8080, authorization_prompt_message=..., success_message=..., open_browser=True,
                      redirect_uri_trailing_slash=True, timeout_seconds=None, token_audience=None, browser=None, **kwargs) -> Credentials
Credentials.from_authorized_user_file(filename, scopes=None)     # attrs: valid, expired, refresh_token; methods: refresh(Request()), to_json()
build(serviceName, version, http=None, ..., credentials=None, cache_discovery=True, num_retries=1, static_discovery=None, ...)
```
Note `run_local_server` default is **port=8080**; pass `port=0` for a random free port. Use "Desktop app" OAuth client type. To get a refresh token pass `access_type="offline", prompt="consent"` in `run_local_server(**kwargs)` (forwarded to `authorization_url`; verify first run yields `refresh_token`).
```python
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
creds = None
if TOKEN.exists(): creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
if not creds or not creds.valid:
    if creds and creds.expired and creds.refresh_token: creds.refresh(Request())
    else: creds = InstalledAppFlow.from_client_secrets_file(str(CLIENT), SCOPES).run_local_server(port=0)
    TOKEN.write_text(creds.to_json()); TOKEN.chmod(0o600)
svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
resp = svc.users().messages().list(userId="me", q="newer_than:14d (from:greenhouse OR from:lever.co)", maxResults=100, pageToken=None).execute()
ids = [m["id"] for m in resp.get("messages", [])]; nxt = resp.get("nextPageToken")
msg = svc.users().messages().get(userId="me", id=ids[0], format="metadata", metadataHeaders=["From","Subject","Date"]).execute()
```
Verified against the bundled discovery doc: `messages.list` params = `userId, q, maxResults, pageToken, labelIds, includeSpamTrash`; response `{messages:[{id,threadId}], nextPageToken, resultSizeEstimate}` (key `messages` is absent when empty). `messages.get` params = `userId, id, format (minimal|full|raw|metadata; default full), metadataHeaders`. Message fields: `id, threadId, labelIds, snippet, internalDate (ms since epoch, as STRING), historyId, sizeEstimate, payload{partId, mimeType, filename, headers[{name,value}], body, parts[]}`. With `format="metadata"` you get `payload.headers` filtered to `metadataHeaders`, `snippet`, `internalDate`, no body. There is no `messages.batchGet` (use `svc.new_batch_http_request()` for batching; `num_retries` in `.execute(num_retries=3)`).
Gmail search syntax: `newer_than:14d` (d/m/y), `after:2026/12/01`, `from:foo@example.com`, `subject:"application received"`, OR must be uppercase and grouped with parentheses `(from:a OR from:b)`, implicit AND by space, `-` negates, `{a b}` is OR-shorthand. Scope `gmail.readonly` is sufficient and needed (the restricted `gmail.metadata` scope does NOT support `q`). Refresh tokens of apps in "Testing" status expire after 7 days. `.execute()` raises `HttpError` (429/403 rateLimitExceeded -> back off).

---------------------------------------------------------------------------

## 10. tavily-python 0.8.5 and exa-py 2.31.0
### Tavily (`tavily/tavily.py`, `tavily/errors.py`)
```python
from tavily import TavilyClient, AsyncTavilyClient
c = TavilyClient(api_key="tvly-...")        # api_key=None + env TAVILY_API_KEY; keyless mode exists (search/extract only, rate-limited) -> raises MissingAPIKeyError for other calls
r = c.search(query, search_depth=None('basic'|'advanced'|'fast'|'ultra-fast'), topic=None('general'|'news'|'finance'), time_range=None('day'|'week'|'month'|'year'),
             start_date=None, end_date=None, days=None, max_age_hours=None, max_results=None, include_domains=None, exclude_domains=None,
             include_answer=None, include_raw_content=None(False|'markdown'|'text'), include_images=None, timeout=60, country=None,
             auto_parameters=None, include_favicon=None, include_usage=None, ..., **kwargs)
```
Returns a plain `dict` (docs: https://docs.tavily.com/documentation/api-reference/endpoint/search): top `query, answer, images, results, response_time, usage?, request_id?`; each result `title, url, content (snippet), score (float), raw_content (only with include_raw_content), favicon, id, published_date`. **`published_date` only appears if `include_published_date=True` (pass via kwargs) or `topic="news"`;** may be null; format like `"Tue, 11 Mar 2025 17:00:00 GMT"`. Errors: `tavily.errors.{UsageLimitExceededError, BadRequestError, ForbiddenError, InvalidAPIKeyError, TimeoutError, MissingAPIKeyError}` (note: `TimeoutError` shadows the builtin if star-imported). Also `.extract(urls)`, `.crawl`, `.map`, `.research` (key required).
### Exa (`exa_py/api.py`)
```python
from exa_py import Exa
ex = Exa(api_key=None|str|Callable, base_url=None, user_agent=None, timeout=600.0)    # env EXA_API_KEY if None
resp = ex.search(query, *, contents=None|{"text":True|{...},"highlights":True,"summary":True}|False, num_results=None, include_domains=None, exclude_domains=None,
                 start_published_date=None, end_published_date=None, start_crawl_date=None, end_crawl_date=None, include_text=None, exclude_text=None,
                 type=None('auto'|'fast'|'deep-lite'|'deep'|'deep-reasoning'|'neural'|'instant'|'lite'), category=None('company'|'news'|'publication'|'personal site'|'financial report'|'people'),
                 user_location=None, moderation=None, timeout=None, ...) -> SearchResponse[Result]
ex.get_contents(urls, **kwargs); ex.search_and_contents(...)  # legacy wrapper kept
```
**`search()` now fetches contents itself** (v2 API: `contents=`); omitting it still returns `text` up to 10,000 chars by default; use `contents=False` for url/title only or `{"highlights": True}` for cheap snippets. `SearchResponse`: `results, resolved_search_type, auto_date, context, cost_dollars, search_time, request_id, warnings, ...`. `Result`: `url, id, title, score, published_date, author, image, favicon, text, summary, highlights, highlight_scores (legacy), subpages, extras, entities, crawl_date`. Dates `start_published_date="2026-12-01T00:00:00.000Z"` (ISO). Error classes in `exa_py/errors.py` (`ExaTimeoutError`; HTTP failures surface as `exa_py` HTTP errors / `requests` errors) - exact hierarchy **UNVERIFIED**. Search results are not run (no key).

---------------------------------------------------------------------------

## 11. pydantic-settings 2.16.4
Requires-Python >=3.11. Verified by running:
```python
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", env_prefix="LANDED_", extra="ignore")
    openai_api_key: SecretStr                       # env LANDED_OPENAI_API_KEY (case-insensitive)
    openai_model_cheap: str = "gpt-6-luna"
    tavily_api_key: SecretStr | None = None
s = Settings(); s.openai_api_key.get_secret_value()   # repr/str -> '**********'
```
Gotchas: with `env_prefix`, env vars need the prefix (use `Field(validation_alias="OPENAI_API_KEY")` / `AliasChoices` to read an un-prefixed name; without prefix, field `openai_api_key` reads `OPENAI_API_KEY`). `extra="ignore"` is needed because `.env` often contains unrelated keys (default `extra="forbid"` for dotenv files raises). Priority: init kwargs > env > .env > secrets dir > defaults. `env_file` path is relative to the CWD, not the module - pass an absolute path.

## 12. typer 0.29.5 (+ rich 15.0.0)
Requires-Python >=3.11. **Typer no longer depends on Click** (deps: pydantic>=2.5.3, shellingham, rich>=13.8, annotated-doc); it ships its own core. Validation messages now come from pydantic (e.g. "Input should be greater than or equal to 1"). `typer.Typer(rich_markup_mode=...)` default is **"rich"**; `pretty_exceptions_enable=True`, `add_completion=True` by default. `typer.testing.CliRunner(charset='utf-8', env=None)` - **no `mix_stderr`/`mix_stderr`-style args**. Verified by running:
```python
from typing import Annotated
import typer
from typer.testing import CliRunner
app = typer.Typer(no_args_is_help=True)
jobs = typer.Typer(help="Job commands")
app.add_typer(jobs, name="jobs")
@app.callback()
def main(ctx: typer.Context,
         json_out: Annotated[bool, typer.Option("--json", help="Machine-readable output")] = False,
         verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False):
    ctx.obj = {"json": json_out, "verbose": verbose}
@jobs.command("list")
def list_(ctx: typer.Context, limit: Annotated[int, typer.Option(min=1)] = 10):
    typer.echo(f"{ctx.obj} {limit}")
r = CliRunner().invoke(app, ["--json", "-v", "jobs", "list", "--limit", "3"])   # exit 0 -> {'json': True, 'verbose': True} 3
```
Global options go BEFORE the subcommand. Invalid value -> exit code 2 with a rich error box on stderr/stdout (`r.output`). Rich output wraps at terminal width; in tests set `env={"COLUMNS":"200","NO_COLOR":"1"}` (or `TERM=dumb`) to keep assertions stable. For JSON mode print with `typer.echo(json.dumps(...))` rather than rich (markup would mangle brackets).

## 13. python-frontmatter 1.3.0
```python
import frontmatter
frontmatter.loads(text, encoding="utf-8", handler=None, **defaults) -> Post
frontmatter.dumps(post, handler=None, **kwargs) -> str      # kwargs are forwarded to handler.export -> yaml.dump
post = frontmatter.Post("body text", zebra=1, apple="Résumé")   # metadata via kwargs; post.metadata (dict), post.content, post["key"]
```
Verified: **default `dumps` SORTS keys alphabetically** (yaml.dump default `sort_keys=True`), but `loads` preserves file order in `post.metadata`. Fix: `frontmatter.dumps(post, sort_keys=False)` - verified order preserved. `allow_unicode=True` and `default_flow_style=False` are already the defaults of `YAMLHandler.export` (`frontmatter/default_handlers.py`, uses `yaml.SafeDumper`), so non-ASCII stays literal. Custom handler works too: subclass `frontmatter.default_handlers.YAMLHandler`, override `export(self, metadata, **kw)`, pass `handler=MyHandler()`. Output format is `---\n<yaml>\n---\n\n<content>` (blank line after the closing fence). `frontmatter.dump(post, fd_or_path)` writes bytes if file opened 'wb'. Metadata values must be YAML-safe (dates become `datetime.date`; SafeDumper rejects arbitrary objects).

## 14. openpyxl 3.1.5
Verified by building and saving a workbook:
```python
from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule, FormulaRule, DataBarRule, ColorScaleRule
from openpyxl.styles import PatternFill
from openpyxl.chart import BarChart, Reference
ws.freeze_panes = "A2";  ws.auto_filter.ref = ws.dimensions
red = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
ws.conditional_formatting.add("C2:C6", CellIsRule(operator="greaterThan", formula=["30"], fill=red))
ws.conditional_formatting.add("A2:D6", FormulaRule(formula=['$B2="applied"'], fill=red))       # formula relative to top-left cell
ws.conditional_formatting.add("C2:C6", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=100, color="638EC6"))
ws["D2"].hyperlink = "https://example.com"; ws["D2"].value = "open"; ws["D2"].style = "Hyperlink"   # or value '=HYPERLINK("url","text")'
ch = BarChart(); ch.type = "col"; ch.add_data(Reference(ws, min_col=3, min_row=1, max_row=6), titles_from_data=True)
ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=6)); ws.add_chart(ch, "F2")
```
Chart classes available in `openpyxl.chart`: Area, Bar (col/bar, stacked via `grouping="stacked"; overlap=100`), Bubble, Doughnut, Line, Pie, ProjectedPie, Radar, Scatter, Stock, Surface (+3D). **No FunnelChart** (not supported; emulate a funnel with a horizontal stacked BarChart). openpyxl never evaluates formulas (cached values empty until opened in Excel/LibreOffice). Rewriting an existing workbook with `load_workbook` drops charts/images it can't round-trip.

## 15. pre-commit 4.7.0 + gitleaks v8.30.1
Latest gitleaks release: **v8.30.1** (2026-03-21; verified via GitHub API). Hook definition (from the repo's `.pre-commit-hooks.yaml`): id `gitleaks`, `entry: gitleaks git --pre-commit --redact --staged --verbose`, `language: golang`, `pass_filenames: false`; alternatives `gitleaks-docker` (language docker_image) and `gitleaks-system` (needs a `gitleaks` binary on PATH).
```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/gitleaks/gitleaks
    rev: v8.30.1
    hooks:
      - id: gitleaks           # or gitleaks-system if the binary is installed (faster, no Go build)
```
Note the repo is now `github.com/gitleaks/gitleaks` (older docs say `zricethezav/gitleaks`; go.mod module is still `github.com/zricethezav/gitleaks/v8`, go 1.24.11).
Go bootstrap: **yes** - `pre_commit/languages/golang.py::get_default_version()` returns `'system'` only if `go` is on PATH, otherwise the default, which downloads a Go toolchain from `https://go.dev/dl/?mode=json` into pre-commit's cache and `go install`s from the repo (first run is slow and needs network; offline CI should use `gitleaks-system`).
CLI (v8.x): **`gitleaks detect` / `gitleaks protect` are deprecated (still present as hidden aliases)**; use `gitleaks git [path]` (history; `--log-opts="--all"`, `--staged`, `--pre-commit`), `gitleaks dir <path>` (alias `files`/`directory`), `gitleaks stdin`. Flags: `--redact`, `-v`, `--report-path f.json`, `--report-format json|csv|sarif|junit`, `--baseline-path`, `-c config.toml`, `--exit-code` (default 1 on leaks). README (master) documents `gitleaks git -v`; deprecation of `detect` per README of recent v8 - **partially UNVERIFIED** (checked that README examples use `git`/`dir`).
Release assets (v8.30.1): `gitleaks_8.30.1_linux_x64.tar.gz`, `gitleaks_8.30.1_darwin_arm64.tar.gz`, also `darwin_x64`, `linux_arm64`, `windows_x64.zip`, `gitleaks_8.30.1_checksums.txt`. Note `x64` (not amd64) and the version in the filename has no `v`.
```bash
curl -sSL https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz | tar -xz gitleaks
./gitleaks git --redact -v --log-opts="--all"
```

## 16. tenacity 9.2.1
```python
from tenacity import (retry, stop_after_attempt, wait_exponential, retry_if_exception_type, before_sleep_log, RetryError)
@retry(stop=stop_after_attempt(4), wait=wait_exponential(multiplier=1, min=1, max=30),     # wait_exponential(multiplier=1, max=big, exp_base=2, min=0)
       retry=retry_if_exception_type((openai.RateLimitError, openai.APIConnectionError)),
       reraise=True, before_sleep=before_sleep_log(logger, logging.WARNING))
def call(...): ...
```
`reraise=True` re-raises the last original exception instead of `RetryError`. Works on async functions unchanged. Also `wait_random_exponential` for jitter, `retry_if_not_exception_type`, `retry_if_result`, `stop_after_delay`, `Retrying(...)` context-style. 9.2.1 installed and imported fine; behavior unchanged vs 8.x for these names.

---------------------------------------------------------------------------

## Unverified / not run
- No live calls to jobboards, OpenAI, Gmail, Tavily, Exa, Browser Use cloud.
- WeasyPrint render/page-box walking (pango not installed on this Mac; only the import-time OSError reproduced).
- crawl4ai `arun` end to end (Chromium build 1260 not installed here).
- browser-use `Browser(cdp_url)` against a real Chrome, Playwright + browser-use sharing one Chrome, init-script persistence, submit-blocking.
- Exa error hierarchy; OpenAI parameter restrictions per gpt-6 model; gitleaks `detect` deprecation wording.

---------------------------------------------------------------------------

## 17. Notification webhooks + httpx 0.29.0 + osascript + launchctl (Stage 8, verified 2026-12-19)

Official pages read with WebFetch on 2026-12-19 (no request was sent to any service; webhook delivery itself is **UNVERIFIED**).

**httpx 0.29.0** (installed source, `inspect.signature`): `httpx.Client(*, timeout=Timeout(5.0), follow_redirects=False, transport=None, trust_env=True, ...)`; `Client.post(url, *, json=None, headers=None, timeout=...) -> Response`; tests use `httpx.Client(transport=httpx.MockTransport(handler))` where `handler(request) -> httpx.Response`. Exceptions: `httpx.TransportError` (base of `TimeoutException`, `ConnectError`, `NetworkError`, ...), `HTTPStatusError` (only from `raise_for_status()`, its message contains the URL - never log it).

**Slack incoming webhook** - https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks
`POST <https://hooks.slack.com/services/T…/B…/…>`, `Content-type: application/json`, body `{"text": "...", "blocks": [...]}` (`text` = notification fallback). Success: HTTP 200 with plain-text body `ok`. Errors: 400 / 403 / 404 with a plain-text error string (`invalid_payload`, `action_prohibited`, `channel_is_archived`, `no_service`, `no_text`, ...). The URL is a secret ("Slack actively searches out and revokes leaked secrets"). Channel / username / icon cannot be overridden. No rate limit stated on that page.
- Escaping (https://docs.slack.dev/messaging/formatting-message-text): `&`, `<`, `>` are control characters in text objects -> `&amp;` `&lt;` `&gt;`; do not HTML-encode anything else. Special mentions are `<!here>` etc.; plain `@channel` is only turned into a mention when `link_names=1` is passed ("disabled by default"). Links: `<url|text>`; spaces break URLs.
- Text object (https://docs.slack.dev/reference/block-kit/composition-objects/text-object): `type` `plain_text` | `mrkdwn`; text 1–3000 chars; markup is only processed for `mrkdwn`; `verbatim: true` (mrkdwn only) stops auto-linking URLs / channel names / mentions. Header block (https://docs.slack.dev/reference/block-kit/blocks/header-block): `{"type": "header", "text": {"type": "plain_text", ...}}`, max 150 chars. Section block: `text` 1–3000 chars (plain_text and mrkdwn both shown in the examples).
- Landed Agent: untrusted text goes into `plain_text` (header + bullets) and into the escaped fallback `text`; only our own link line is `mrkdwn`.

**Feishu (Lark) custom bot** - https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot
`POST https://open.feishu.cn/open-apis/bot/v2/hook/<token>`, `Content-Type: application/json`. Rich text: `{"msg_type": "post", "content": {"post": {"zh_cn": {"title": "...", "content": [[{"tag": "text", "text": "..."}], [{"tag": "a", "text": "...", "href": "http://..."}]]}}}}` (each inner list is one paragraph; at least one language). `text` tag has optional `un_escape` (default false). `<at user_id="all">` markup is documented only for `msg_type: "text"`; post uses a separate `{"tag": "at"}` node. Success body: `{"code": 0, "msg": "success", "data": {}}` (`StatusCode`/`StatusMessage` are legacy) - **check `code`, HTTP 200 is not enough**. Errors: 9499 Bad Request, 19021 sign mismatch, 19022 IP not allowed, 19024 keyword not found, 11232 rate limited. Limits: 100 req/min and 5 req/s per bot, body ≤ 20 KB. Optional signature: body fields `timestamp` (string, seconds) + `sign` = Base64(HmacSHA256(key=f"{timestamp}\n{secret}", msg=b"")) - needs a secret Landed Agent does not have a setting for (not implemented).

**Discord webhook** - https://docs.discord.com/developers/resources/webhook (Execute Webhook) and https://docs.discord.com/developers/resources/message
`POST /webhooks/{id}/{token}` (the full `https://discord.com/api/webhooks/...` URL from the channel settings); at least one of `content` (≤ 2000 chars) / `embeds` (≤ 10) / ...; returns `204 No Content` unless `?wait=true` (then the message). Embed: `title` ≤ 256, `description` ≤ 4096, `url`, `color` (integer), `timestamp`; total ≤ 6000 chars, violations -> 400. `allowed_mentions: {"parse": []}` "completely suppress[es] all mentions" (webhooks default to `parse: ["users"]`). Mentions are `<@id>`, `<@&id>`, `<#id>`, `@everyone`/`@here`. **UNVERIFIED**: backslash-escaping of markdown (`\*`) - not on the developer pages; the support article (support.discord.com 210298617) returned 403.

**Telegram Bot API** - https://core.telegram.org/bots/api
`https://api.telegram.org/bot<token>/sendMessage` (HTTPS only, GET or POST, `application/json` accepted, UTF-8). Response always has `ok` (bool); on error `description`, `error_code`, optional `parameters.retry_after` (seconds, flood control). `sendMessage`: `chat_id` (int or `@channelusername`), `text` 1–4096 chars after entity parsing, `parse_mode`, `link_preview_options`, `disable_notification`. HTML style: tags `b/strong i/em u s code pre a href blockquote ...` only; every `<`, `>`, `&` that is not markup must become `&lt;` `&gt;` `&amp;`; named entities supported: only `&lt; &gt; &amp; &quot;`. `<a href>` documents URLs and `tg://user?id=` - custom schemes such as `obsidian://` are **UNVERIFIED**, so Landed Agent shows those as text.

**osascript** (`man osascript`, macOS 27): `osascript [-l language] [-i] [-s flags] [-e statement | programfile] [argument ...]`; "Any arguments following the script will be passed as a list of strings to the direct parameter of the run handler". Verified locally: `osascript -e 'on run argv' -e 'return item 1 of argv' -e 'end run' -- '-e " ") & do shell script "x" & ("'` returns the argument verbatim (`--` ends option parsing; nothing is evaluated). `display notification <text> with title <text> subtitle <text>` is the Standard Additions command used by DESIGN_SYSTEM §8.5.

**launchctl** (`man launchctl`, macOS 27): `launchctl bootstrap|bootout domain-target [service-path ...] | service-target`; `enable|disable service-target`; `kickstart [-kp] service-target`; `print domain-target|service-target` (output "is NOT API" - only its exit status is used). Targets: `gui/<uid>/[service-name]`, e.g. `gui/501/com.landedagent.daily`. `plistlib` (stdlib) parses the commented `.plist.example` (comments and DOCTYPE are ignored) and escapes `& < >` on `dumps`.

### 17.1 Stage 8A review round 1 additions (verified 2026-12-19)

**Claude Code CLI 2.1.326** (`claude --help` of the local binary `/opt/homebrew/Caskroom/claude-code/2.1.326/claude`; facts `scripts/run_daily.sh` relies on):
- `--restricted`: removes the code-running built-in tools (Bash, …) and WebFetch unless `--tools` names them; ignores the user / project / local settings files (managed settings and `--settings` still apply; add `--strict-mcp-config` to skip their MCP servers); confines file tools to the working directories; refuses `bypassPermissions`; only a person or the configured permission handler may approve writes to settings / git / tool-config files.
- `--tools <tools...>`: `""` = none, `default`, or tool names (run_daily.sh passes `Bash,Read,Write`).
- `--strict-mcp-config`: only MCP servers from `--mcp-config` (none here).
- `--permission-mode` choices: `acceptEdits`, `auto`, `bypassPermissions`, `manual`, `dontAsk`, `plan`.
- `--settings <file-or-json>`: extra settings file; per https://code.claude.com/docs/en/settings it ranks above user / project / local and below managed, and list settings such as `permissions.allow` merge across files.

**Permissions** - https://code.claude.com/docs/en/permissions
- Rules are evaluated deny -> ask -> allow; the first match wins.
- `dontAsk` "auto-denies every call that would otherwise prompt"; file reads in the working directories, other actions that need no approval, and tools pre-approved by `permissions.allow` still run. A built-in read-only Bash set (`ls`, `cat`, `echo`, `pwd`, `head`, `tail`, `grep`, `find`, `wc`, `which`, `diff`, `stat`, `du`, `cd`, read-only git) runs without a prompt in the working directories - hence the explicit `Bash(cat:*)` … denies and the `Read(...)` denies for secrets in `scripts/headless.settings.json`.
- "`Edit` rules apply to all built-in tools that edit files" (so `Edit(./vault/.landed/**)` covers Write); a `Read` deny also blocks Edit / Write on the same path (Write: v2.1.228+).
- `Bash(ls:*)` == `Bash(ls *)`; `:*` is only recognised at the end of a rule. Compound commands are split on `&& || ; | |& &` and newlines and every sub-command must be allowed. The page states Bash rules are not a security boundary - the guard hook is the boundary in headless runs.
- Path patterns use gitignore syntax: `//path` absolute, `/path` relative to the settings file, `./path` relative to the working directory, bare `.env` == `**/.env`.

**Hooks** - https://code.claude.com/docs/en/hooks
- Exit 0 = success (silence does not approve anything); exit 2 blocks a PreToolUse call (stderr is the reason). Any other exit code, failing to start, invalid JSON output or a timeout is non-blocking (the call proceeds) unless the hook sets `"onFailure": "block"` (`"continue"` | `"block"`, command / http / mcp_tool hooks, Claude Code v2.1.295+); with `block` a failure acts like exit 2. Default command-hook timeout: 600 s.
- The local 2.1.326 binary contains the `onFailure` field in its hook schema next to `timeout` / `statusMessage`, and the validation message "a hook matcher's onFailure isn't "continue" or "block"", so `scripts/headless.settings.json` sets `"onFailure": "block"`.

**Broken settings are skipped in `-p`** - https://code.claude.com/docs/en/settings: "A `-p` run shows no dialog… Claude Code skips a broken user, project, or local file or its broken values and continues with the rest"; stderr then lists "These settings did not load, so nothing in them is in effect, including hooks, permission rules…". `claude doctor` lists rejected entries. **UNVERIFIED**: whether a broken `--settings` file is treated the same way (the page names user / project / local); `tests/test_run_daily.py` therefore pins the file's shape.

**`.mcp.json` environment expansion** - https://code.claude.com/docs/en/mcp ("Environment variable expansion in .mcp.json"): `${VAR}` and `${VAR:-default}` are expanded in `command`, `args`, `env`, `url` and `headers`. An unset variable without a default still loads the server, warns in `claude mcp list` / `/mcp`, and passes the literal `${VAR}`; an empty value counts as set. Some credential variables (e.g. `ANTHROPIC_API_KEY`) read as empty in remote `url` / `headers`. `.mcp.json.example` and the doctor fix use `${TAVILY_API_KEY}` / `${EXA_API_KEY}`, never literal keys.

**launchd PATH**: `_PATH_STDPATH` is `"/usr/bin:/bin:/usr/sbin:/sbin"` (`MacOSX.sdk/usr/include/paths.h`); `man launchd.plist` says a relative `Program` is resolved with `_PATH_STDPATH`. **UNVERIFIED**: that the job's own `PATH` equals it; `scheduler.DAILY_PATH` (used by `doctor` to look up `uv` / `claude`) is `_PATH_STDPATH` + the directories run_daily.sh appends.

**httpx 0.29.0 proxies and retries** (installed source + local runs, no request sent): `httpx.Client()` (`trust_env=True`) reads `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` when it is built. `ALL_PROXY=socks5://…` without `socksio` raises `ImportError` ("install httpx[socks]"); an unknown scheme raises `ValueError("Unknown scheme for proxy URL …")` whose message contains the proxy URL (never shown or logged). `ConnectError` / `ConnectTimeout` / `PoolTimeout` mean the request was not sent (safe to retry); `ReadTimeout`, `WriteTimeout`, `RemoteProtocolError` may mean it arrived, so they are not retried (no duplicate notifications). Notifier retries: connection failures and HTTP 429 only, at most 3 attempts; 5xx is not retried.

**Retry-After**: HTTP `Retry-After: <seconds>` is standard (RFC 9110 §10.2.3); Telegram's `parameters.retry_after` is documented above. Whether Slack / Discord / Feishu send it on 429 is **UNVERIFIED**; the notifier honours either form up to 30 s and otherwise reports the wait.

**macOS notifications**: `errAEEventNotPermitted = -1743` ("the target of the AppleEvent does not allow this sender to execute this event", `AE.framework/Headers/AppleEvents.h`). **UNVERIFIED**: that `display notification` reports -1743 when notifications are not allowed, and the exact System Settings path (系统设置 → 通知 → 脚本编辑器) named in the fix.

**Slack `obsidian://` links**: whether Slack renders `<obsidian://…|text>` as a clickable link is **UNVERIFIED** (the formatting page documents `<url|text>` with http(s) examples only). The Slack payload still sends it as an mrkdwn link block, so if Slack does not link it the text "打开今日晨报" stays readable; Feishu, Discord and Telegram show the Obsidian link as text ("…（在 Obsidian 中）").

### 17.2 Stage 8A review round 2 additions (verified 2026-12-19, local only)

**lockf(1)** (`man lockf`, macOS 27, `/usr/bin/lockf`): `lockf [-knsw] [-t seconds] file command [arguments]` and `lockf [-s] [-t seconds] fd` ("If no command is supplied, then fd must be a file descriptor… This can be used to lock inside a shell script"). BSD-style locking as in flock(2): "the mere existence of the file is not considered to constitute a lock"; "In no event will lockf break a lock that is held by another process". `-t 0` fails at once; exit `EX_TEMPFAIL` (75) when already locked, `EX_CANTCREAT` / `EX_OSERR` / `EX_USAGE` otherwise. Verified locally: `exec 9>>f; lockf -s -t 0 9` → 0, a second shell → 75, the lock stays while the first shell keeps fd 9 open (also after `lockf` itself exited) and is gone once that shell exits; a SIGKILLed holder releases it (`tests/test_run_daily.py`). Linux fallback `flock -n 9` (util-linux; exit 1 when locked) is **UNVERIFIED** here (no Linux machine).

**SQLite read-only URIs** (Python 3.12 `sqlite3`, `uri=True`; https://www.sqlite.org/uri.html): `file:…?mode=ro` opens read-only, but on a WAL database it leaves `-wal` / `-shm` files behind when none existed (verified locally); `?immutable=1` reads without locks and creates nothing (verified: database bytes and directory listing unchanged). doctor uses `immutable=1` only when no `-wal` file exists (no connection open) and `mode=ro` otherwise. A 0-byte file opens and reports `no such table`; a non-SQLite file raises `sqlite3.DatabaseError("file is not a database")`; a directory raises `sqlite3.OperationalError("disk I/O error")`. `Path.as_uri()` percent-encodes spaces, `#` and `?`.

**httpx 0.29.0 certificate settings** (`httpx/_config.py` `create_ssl_context`, installed source): with `trust_env=True` (default) `SSL_CERT_FILE` → `ssl.create_default_context(cafile=…)`, else `SSL_CERT_DIR` → `capath=…`. A missing `SSL_CERT_FILE` raises `FileNotFoundError` when the client is built (verified); a file that is not a certificate raises `ssl.SSLError` (an `OSError`); a missing `SSL_CERT_DIR` does not raise (verified).

**`float()` edge cases** (Python 3.12): `float("inf")`, `float("1e400")` → `inf`; `float("nan")` → `nan`; `float(10**400)` raises `OverflowError`; `round(inf)` raises `OverflowError`. The notifier accepts only `math.isfinite` values ≥ 0 for `Retry-After` / `retry_after`.

**rich help wrapping** (typer 0.29.5 + rich 15.0.0, measured): help cells wrap only at spaces; a run of CJK text plus the next English word that is wider than the column is cut with "…" (e.g. at 60 columns). Help texts in `cli_ops` therefore keep CJK runs short; `tests/test_cli_ops.py::test_help_texts_are_never_clipped` checks 60 and 80 columns.

**macOS `/usr/bin/python3`**: a stub that runs the Xcode / command line tools Python under `xcode-select -p` and otherwise offers to install them (observed behaviour; Apple documentation not checked: **UNVERIFIED** wording). doctor only checks that `<xcode-select -p>/usr/bin/python3` (or `/Library/Developer/CommandLineTools/usr/bin/python3`) exists, never runs the stub.

## 18. Obsidian, Dataview, Tasks, Kanban, preview tooling (Stage 8B, verified 2026-12-19)

Read with WebFetch / downloaded sources on 2026-12-19. Nothing here was run inside a real Obsidian; what needs a real vault is marked **UNVERIFIED** (see the checklist in the Stage 8B report).

### 18.1 Tasks plugin

- **Tasks inside callouts and blockquotes** - https://publish.obsidian.md/tasks/Getting+Started/Getting+Started ("Tasks in Blockquotes and Callouts"): since Tasks 1.11.1, tasks in callouts and blockquotes are found by queries. Obsidian 1.6.0–1.6.3 had a bug here, fixed in 1.6.5+. In **Live Preview**, ticking a checkbox inside a callout does not let Tasks add the done date or the next recurrence (Tasks shows a warning); use the command "Tasks: Toggle Done" or Reading View. Ticking a task in a `tasks` **query result** works in every mode, also when the query block itself sits inside a callout (the Live Preview limitation is Tasks issue #1768). Headings: the page says "When tasks are in callouts, any preceding heading in the callout is not read by Tasks", and `group by heading` uses the previous heading *outside* the callout, or `(No Heading)` if there is none (Tasks issue #1989). So a task in a `[!question]` callout under `## 待人工确认` still has the heading 待人工确认; a `> ## …` line inside the callout never counts.
- **Filters** - https://publish.obsidian.md/tasks/Queries/Filters: `not done`, `due before tomorrow`, `path (includes|does not include) <string>`, `path regex (matches|does not match) /…/`, `heading (includes|does not include) <string>` ("Always tries to match the closest heading above the task, regardless of heading level"; text filters are case-insensitive, `regex` filters case-sensitive; the path includes the `.md` extension), The dashboard's 今日待办 uses `not done` · `due before tomorrow` · `path does not include 00_Dashboard` · `path regex does not match /(^|\/)_[^\/]*$/` · `sort by due`; its 待人工确认 callout uses `not done` · `path includes 05_Daily_Briefings` · `heading includes 待人工确认` · `sort by path reverse`. `scripts/obsidian_preview.py` evaluates exactly these lines (the sort lines included) and aborts on any other instruction.
- **Sorting** - https://publish.obsidian.md/tasks/Queries/Sorting: `sort by due` and `sort by path` (the path without the file extension) exist; `reverse` after the property (`sort by path reverse`) reverses that sort. Several `sort by` lines are allowed and the first has the highest priority; Tasks then appends its default sorts (`status.type`, `urgency`, `due`, `priority`, `path`), and the query's own sorts take precedence over them. Briefing file names start with the date (`2026-12-19_Briefing.md`), so `sort by path reverse` lists the newest briefing first; the preview sorts the same way (query sorts, then `due`, then `path`; it does not model `status.type`, `urgency` or `priority`, which are equal for these open, undated tasks).
- **Layout** - https://publish.obsidian.md/tasks/Queries/Layout: the task count ("Total number of tasks") is shown at the bottom of the results by default (`hide task count` hides it); each task shows a backlink (`hide backlink`). The page gives no example of the count text, so the dashboard hints say 「列表为空」 and never quote it.

### 18.2 obsidian-kanban 2.0.51 (mgmeyers/obsidian-kanban, source of the 2.0.51 release)

- File format (`src/parsers/common.ts`, `src/parsers/formats/list.ts`, docs "How do I create a Kanban board"): frontmatter `kanban-plugin: board`; each lane is `## <title>` followed by `- [ ] <card>` items; the board settings are a JSON footer `%% kanban:settings` + fenced block + `%%`. Settings keys used: `list-collapse` (array of booleans, one per lane), `hide-card-count`, `show-checkboxes`, `date-trigger` (`@`), `date-format`, `date-display-format` (moment formats).
- Dates (`src/parsers/helpers/hydrateBoard.ts`, docs "How do I add a date to a card", "Date trigger"): `@{YYYY-MM-DD}` in a card is parsed with `date-format` and shown as `kanban-plugin__item-metadata-date`; `move-dates` defaults to true (`globalValue ?? true` in `src/Settings.ts`), i.e. the date is shown in the card footer. `@[[…]]` would be a date *link* (not used).
- `<br>` inside a card is a line break (docs "New line trigger"); a trailing `(N)` in a lane title is read as a WIP limit, so lane titles never end with a number in parentheses.
- Text outside lanes is not shown in board view and is not part of the parsed board; when the plugin re-saves the file it is dropped. That is why the "dragging does not change the status" notice is a lane of its own (`## ℹ️ 只读看板`, one card) instead of a callout above the first lane; `list-collapse` therefore has 10 entries (the info lane first, open). A card the user drags to another lane is put back by the next `landed vault board` (the board is regenerated from the frontmatter).
- Styling: the board view exposes no `cssclasses` hook, so the Kanban rules in `landed.css` (`.kanban-plugin__item`, `.kanban-plugin__item-title-wrapper`, `.kanban-plugin__lane-items`, `.kanban-plugin__lane-title-count`) are unscoped and apply to every Kanban board in the vault (spacing and the count colour only). **UNVERIFIED** in a real vault: collapsed lanes, the date chip and the card spacing in `landed.css`.

### 18.3 Dataview (blacksmithgu/obsidian-dataview, `src/api/inline-api.ts`, master)

- `dv.container` (the block's element), `dv.luxon` (Luxon), `dv.page(path | Link)` (resolved like a link: the extension may be left out, per https://blacksmithgu.github.io/obsidian-dataview/api/code-reference/), `dv.pages('"folder"')`, `dv.array(v)`, `dv.date(text | DateTime)`, `dv.fileLink(path, embed = false, display?)`.
- `dv.el(tag, value, {container = dv.container, ...DomElementInfo})`: the value is rendered with `renderValue` (Markdown, so a `Link` becomes a clickable internal link) into a new element created in `container`; the element is returned. The docs only mention `cls` / `attr`; the `container` option is in the source only (**UNVERIFIED** in a running vault). A link's `display` is rendered as Markdown link text, so the dashboard sanitises every display text first (`safe()`), and links to file names with `` ` % $ = { } < > ~ \ `` are shown as plain text.
- DataviewJS needs "Enable JavaScript Queries" in Dataview's settings; `dv.view()` cannot read files in dot-folders (not used).

### 18.4 Obsidian (help pages + `obsidian.d.ts`, obsidianmd/obsidian-api master)

- Links - https://obsidian.md/help/links: "A string which contains the following characters may not work as a link: `# | ^ : %% [[ ]]`"; Markdown links need a URL-encoded destination (`%20`), paths start at the vault root. Hence `board.note_link`'s Markdown-link fallback.
- Callouts - https://obsidian.md/help/callouts: `> [!type] Custom title`, `+` / `-` right after the type makes it foldable (open / closed); type names are case-insensitive, unknown types fall back to `note`. Types used: `info`, `todo`, `summary` (alias of `abstract`), `warning`, `question`, `danger`, `success`.
- Properties - https://obsidian.md/help/properties: `cssclasses` (type List) is a default property that "allows you to style individual notes using CSS snippets" (`cssclass` is a deprecated alias); used: `landed-dashboard`, `landed-note`, `landed-briefing`. Settings → Editor → Properties in document: Visible (default, properties at the top of the note) / Hidden / Source. Snippets are enabled through `.obsidian/appearance.json` `enabledCssSnippets` (already in `vault_template`).
- Properties CSS variables - https://docs.obsidian.md/Reference/CSS+variables/Editor/Properties: `--metadata-display-reading` ("Display in reading mode") and `--metadata-display-editing` ("Display in editing mode"). `landed.css` sets both to `none` on `.landed-dashboard` and `--metadata-display-reading: none` on `.landed-briefing` (`cssclasses` land on the note's view, so the variable is inherited by the properties block inside it). The page documents the variables but no class name and no example value: that `none` hides the block is an inference, **UNVERIFIED** in a real vault. The preview honours it (`.metadata-container { display: var(--metadata-display-reading, block) }`).
- DOM helpers (`obsidian.d.ts`): `HTMLElement.createEl(tag, o?: DomElementInfo | string, callback?)` with `DomElementInfo { cls, text, attr, title, parent, value, type, prepend, placeholder, href }`; `setText(text)`; `addClass(...)`; `MetadataCache.getFirstLinkpathDest(linkpath, sourcePath)`.
- Inline title - https://docs.obsidian.md/Reference/CSS+variables/Editor/Inline+title: only appearance variables (`--inline-title-color`, `--inline-title-font`, `--inline-title-size`, …); "To see inline titles, you need to enable Settings → Appearance → Show inline title". No documented `app.json` / `appearance.json` key, so `vault_template` ships no setting for it; `👋 从这里开始.md` tells the user they can turn it off (it repeats the H1). Whether it is on in the user's vault is **UNVERIFIED**.

### 18.5 Preview tooling (`scripts/obsidian_preview.py`, installed packages)

- **markdown-it-py 4.4.0** (installed source): `MarkdownIt(config="commonmark", options_update=None, *, renderer_cls=RendererHTML)`; `.enable(["table", "strikethrough"])`; `.render(src)`, `.renderInline(src)`. With `{"breaks": True}` a single newline renders as `<br />\n` (`xhtmlOut` is on in the commonmark preset; verified), matching Obsidian's default (strict line breaks off).
- **Playwright 1.66.1** (installed, `inspect.signature`): `Browser.new_context(*, viewport=…, device_scale_factor=…, offline=…, …)` (the script opens every page in an `offline=True` context), `BrowserContext.new_page()`, `BrowserContext.close()`, `Page.route(url, handler)` (the script also aborts every request: `route.abort()`), `Page.set_content(html, *, timeout=None, wait_until=None)`, `Page.wait_for_selector(selector, *, timeout=…)`, `Page.screenshot(*, path=…, full_page=…)`.
- CSS system colours `Canvas` / `CanvasText` follow `color-scheme: light | dark` and `color-mix(in srgb, …)` (CSS Color 4/5, Chromium) - used so the preview adds no colour values of its own; the result is an approximation of Obsidian's default theme, not the theme itself.

## 19. Chrome remote debugging: `DevToolsActivePort`, `lsof`, `ps` (Stage 9, verified 2026-12-19)

**Finding: Chrome writes `<user-data-dir>/DevToolsActivePort` only for `--remote-debugging-port=0`.** The fixed `CHROME_CDP_PORT` that `landed chrome launch` uses never gets one.

Chromium source (`main`):
- **`chrome/browser/devtools/remote_debugging_server.cc`, `RemoteDebuggingServer::GetInstance`.** `base::FilePath output_dir;` is set only inside `if (*port == 0) {` (comment: "The client requested an ephemeral port. Must write the selected port to a well-known location in the profile directory to bootstrap the connection process"), via `base::PathService::Get(chrome::DIR_USER_DATA, &output_dir)`. It is then passed to `StartHttpServer(std::make_unique<TCPServerSocketFactory>(*port), output_dir, …)`. For any other port `output_dir` stays empty. The approval mode (`StartHttpServerInApprovalModeIfEnabled`, the chrome://inspect "allow remote debugging" pref) always passes `DIR_USER_DATA`; `/apply` does not use it.
- **`content/browser/devtools/devtools_http_handler.cc`, `StartServerOnHandlerThread`.** It writes the file only under `if (!output_directory.empty()) {`, as `"%d\n%s"` (port, then the browser target path `/devtools/browser/<id>`), with `base::ImportantFileWriter::WriteFileAtomically`. The write is a temp file plus rename, so a symlink at the target is replaced, not followed.

Reproduced with the Playwright test Chromium (Google Chrome for Testing 161.0.8219.4, macOS):
- `--remote-debugging-port=<fixed> --remote-debugging-address=127.0.0.1 --user-data-dir=<tmp>`: no `DevToolsActivePort` appears; `/json/version` answers.
- `--remote-debugging-port=0`: the file holds `55350\n/devtools/browser/b3c3d899-…`.

So the job-search Chrome is now identified by the process that holds the port (`auto_applier.listening_commands` / `verify_profile`, and `ours()` in `scripts/launch_chrome.sh`):
- **`lsof`** (macOS lsof 4.91 man page; https://lsof.readthedocs.io/en/latest/manpage/):
  - We run `-nP -iTCP:<port> -sTCP:LISTEN -Fpn`.
  - `-i` takes `[46][protocol][@hostname|hostaddr][:service|port]`. "to list only network files with TCP state LISTEN, use: -iTCP -sTCP:LISTEN".
  - In `-F` output, `p` is "process ID (always selected)", `f` is "file descriptor (always selected)", and `n` is "file name, comment, Internet address" (e.g. `n127.0.0.1:9222`, `n*:9222`, `n[::1]:9222`).
  - "Lsof returns a one (1) if any error was detected", including when nothing was found.
  - When lsof is built with `HASSECURITY`, "The non-root user may list only open files of processes with the same user IDentification number". A process owned by another user is then invisible, which we read as "cannot tell".
- **`ps`**: we run `ps -ww -o command= -p <pid>`.
  - macOS `ps(1)`: "If the -w option is specified more than once, ps will use as many columns as necessary without regard for your window size".
  - procps (https://man7.org/linux/man-pages/man1/ps.1.html): "Use this option twice for unlimited width"; `args` (alias `command`) is "A command with all its arguments as a string … The column contents may include spaces".
  - The arguments are joined with spaces, so a `--user-data-dir` path containing spaces is ambiguous. It is resolved as the longest space-cut prefix that is an existing directory.
  - Reproduced: the Chromium browser process is the PID `lsof` reports for the port, and its `ps` line carries `--remote-debugging-port=<port> … --user-data-dir=<dir> …` as launched.
  - **Locale (reproduced on macOS 27.2.1):**
    - Under the C locale (`env -i PATH=/usr/bin:/bin`), macOS `ps` vis-escapes non-ASCII: `--user-data-dir=/tmp/s9-probe/求职 profile` shows as `…/M-fM-1M^BM-hM^AM^L profile`.
    - With `LC_ALL=en_US.UTF-8` it shows `…/求职 profile`.
    - So `ps` always runs with a UTF-8 locale (`C.UTF-8` off macOS).
    - On Linux `/proc/<pid>/cmdline` (NUL-separated argv, no locale) is read first.
  - On macOS the `ps` command column starts with the executable path, which can differ from `argv[0]` (e.g. Python.framework). Only the switches are compared.
- **Chromium switches** (`base/command_line.cc`, `main`):
  - On POSIX, `kSwitchPrefixes` is `{"--", "-"}`.
  - `AppendSwitchNative` strips the prefix and stores the value with `InsertOrAssign(switches_, key, …)`, so the last value of a repeated switch wins.
  - `AppendSwitchesAndArguments` stops parsing switches at the terminator `--`: `parse_switches &= (arg != kSwitchTerminator)`.
  - The check follows all three rules. It looks only before ` -- `, accepts both prefixes, and takes the last value.
- **Why not an ephemeral port** (option "launch with `--remote-debugging-port=0` and read the file"):
  - `content/child/runtime_features.cc` (`main`) sets the automation flag for port 0 only. Code: `if (base::StringToInt(port_str, &port) && port == 0) { WebRuntimeFeatures::EnableAutomationControlled(true); }`. Comment: "If the caller provides a specific port number, this is more likely for attaching a debugger, so we should leave EnableAutomationControlled unset to ensure the browser behaves as it does when not under automation control".
  - In the same table, `switches::kEnableAutomation`, `kHeadless` and `kRemoteDebuggingPipe` also set `EnableAutomationControlled`.
  - `third_party/blink/renderer/core/frame/navigator.cc` reads that flag: `bool Navigator::webdriver() const { if (RuntimeEnabledFeatures::AutomationControlledEnabled()) return true; … }`.
  - So with port 0 every job site would see `navigator.webdriver === true`, as for a ChromeDriver session. The fixed port keeps the job-search Chrome a normal browser.
- **Not used either:** `Browser.getBrowserCommandLine` (`Browser.pdl`: "Returns the command line switches for the browser process if, and only if --enable-automation is on the commandline"). `--enable-automation` sets the same automation flag.
- **Limit:**
  - A program of the same user can fake its argv, just as it could fake the file. That attacker is out of scope (it could read the profile directly).
  - The check catches the realistic case: another browser or tool on the port.
  - Not run against every Chrome channel or on Linux. On Linux, `lsof` may be missing; the answer is then "cannot tell" (`ours: null`), which is refused (fail closed): nothing is filled or submitted until lsof is installed.
