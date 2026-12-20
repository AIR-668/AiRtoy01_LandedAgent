"""STAR stories ↔ company values: load the story notes, map them, list the gaps (INTERFACES §7).

* :func:`load_stories` reads ``01_Profile_Base/STAR_Stories/*.md`` notes with ``type: star``
  (§2.6): frontmatter (title, competencies, tags, source_fact_ids) plus the Situation / Task /
  Action / Result sections. Templates (``type: template``, ``_*.md``) are skipped; broken notes
  are logged and skipped.
* :data:`VALUE_FRAMEWORKS` holds the value lists of ``amazon_lp`` (16 Leadership Principles),
  ``google`` (the four hiring attributes), ``meta`` (the six company values) and ``generic``
  (common behavioural competencies). Each value has English + Chinese keywords, ``aliases``
  (competency keys from other frameworks, so a story tagged ``dive-deep`` also maps to Google's
  *General cognitive ability*) and a concrete idea for the story to write when it is missing.
* :func:`match_stories` scores every story against every value: competency / tag keys first,
  keywords in the story text second (English keywords must start a word, keywords of ≤ 3
  letters must be a whole word; Chinese keywords are substrings), optionally blended with
  embedding similarity (an injected ``embed`` function — never called in tests). Values without
  a story ≥ ``min_score`` become gaps with a suggestion.
* :data:`FRAMEWORK_LABELS`, :data:`METHOD_LABELS` and :func:`strength_label` are the names
  people see (``google`` → ``Google 风格``, ``keyword`` → ``按关键词匹配``, 0.72 → ``强``).

Story notes are the user's own text, but they still go into generated notes only through the
prep builder's escaping.
"""

from __future__ import annotations

import functools
import logging
import math
import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from landed_agent.errors import ConfigError, LandedError, SchemaValidationError, VaultError
from landed_agent.schemas import CompanyNote, single_line
from landed_agent.vault_io import get_section, read_note, slugify

__all__ = [
    "FRAMEWORK_LABELS",
    "FRAMEWORK_SOURCE_LABELS",
    "METHOD_LABELS",
    "STRENGTH_LEGEND",
    "VALUE_FRAMEWORKS",
    "CompanyValue",
    "Embedder",
    "StarGap",
    "StarMapping",
    "StarStory",
    "StoryMatch",
    "ValueMatch",
    "framework_label",
    "framework_origin",
    "load_stories",
    "match_stories",
    "normalize_key",
    "resolve_framework",
    "strength_label",
    "strength_text",
    "values_for",
]

logger = logging.getLogger(__name__)

#: ``embed(texts) -> vectors`` (one vector per text, same order); e.g. ``LLMClient.embed``.
Embedder = Callable[[list[str]], list[list[float]]]

_SECTIONS = ("Situation", "Task", "Action", "Result")
_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_OBSIDIAN_COMMENT = re.compile(r"%%.*?(?:%%|\Z)", re.DOTALL)
_SENTENCE_END = re.compile(r"(?<=[。！？.!?])\s*")
_HINT_MAX = 140
_CJK_CHAR = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_WHOLE_WORD_MAX = 3

#: Display names of the value frameworks (``custom`` = the company note's own ``values`` list).
FRAMEWORK_LABELS: dict[str, str] = {
    "amazon_lp": "Amazon 领导力准则",
    "google": "Google 风格",
    "meta": "Meta 风格",
    "generic": "通用价值观",
    "custom": "公司自定义",
}
#: Where the framework came from (see :func:`framework_origin`).
FRAMEWORK_SOURCE_LABELS: dict[str, str] = {
    "option": "按 `--framework` 指定",
    "company_values": "来自公司笔记的 `values`",
    "company_framework": "来自公司笔记的 `values_framework`",
    "default_unknown": "公司笔记的 `values_framework` 无法识别，按默认",
    "default_no_field": "默认：公司笔记没有写 `values_framework`",
    "default_no_note": "默认：没有公司笔记",
}
#: Display names of the matching methods.
METHOD_LABELS: dict[str, str] = {
    "keyword": "按关键词匹配",
    "keyword+embedding": "关键词 + 语义匹配",
}


def framework_label(key: str) -> str:
    """``google`` → ``Google 风格`` (unknown keys are returned unchanged)."""
    return FRAMEWORK_LABELS.get(key, key)


_STRONG = 0.6
_MEDIUM = 0.35
#: What 强 / 中 / 弱 mean (shown with the STAR table in the terminal and the doc).
STRENGTH_LEGEND = f"匹配度：强 ≥ {_STRONG:.2f} · 中 ≥ {_MEDIUM:.2f} · 弱 < {_MEDIUM:.2f}"


def strength_label(score: float) -> str:
    """``强`` (≥ 0.60), ``中`` (≥ 0.35) or ``弱`` for a match score."""
    if score >= _STRONG:
        return "强"
    if score >= _MEDIUM:
        return "中"
    return "弱"


def strength_text(score: float) -> str:
    """``强 0.72`` — the one number format of the terminal and the doc."""
    return f"{strength_label(score)} {score:.2f}"


def normalize_key(value: str) -> str:
    """Competency / value key: lower case, words joined by ``-`` (``Dive Deep`` → ``dive-deep``)."""
    text = single_line(str(value)).casefold().replace("&", " and ").replace("'", "")
    return re.sub(r"[^\w]+", "-", text).strip("-_")


# ── stories ─────────────────────────────────────────────────────────────────────────────────


class StarStory(BaseModel):
    """One STAR story note (§2.6) with its four parsed sections."""

    path: Path
    title: str
    competencies: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    source_fact_ids: list[str] = Field(default_factory=list)
    situation: str = ""
    task: str = ""
    action: str = ""
    result: str = ""

    @property
    def name(self) -> str:
        """The note name (file stem), the target of ``[[wikilinks]]``."""
        return self.path.stem

    @property
    def link(self) -> str:
        """``[[<note name>]]``."""
        return f"[[{self.name}]]"

    @property
    def keys(self) -> set[str]:
        """Normalised competency keys."""
        return {normalize_key(c) for c in self.competencies if str(c).strip()}

    @property
    def tag_keys(self) -> set[str]:
        """Normalised tags."""
        return {normalize_key(t) for t in self.tags if str(t).strip()}

    def text(self) -> str:
        """Title + tags + the four sections, for keyword and embedding matching."""
        parts = [self.title, " ".join(self.tags), self.situation, self.task, self.action]
        parts.append(self.result)
        return "\n".join(part for part in parts if part)


def _str_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, Iterable):
        return [single_line(str(item)) for item in value if str(item).strip()]
    return []


def _section(content: str, title: str) -> str:
    body = get_section(content, title) or ""
    body = _OBSIDIAN_COMMENT.sub("", _HTML_COMMENT.sub("", body))
    return body.strip()


def load_stories(directory: Path) -> list[StarStory]:
    """Every ``type: star`` note in ``directory`` (sorted by file name).

    Files starting with ``_`` or ``.`` and notes of any other type (``STAR_Template.md`` is
    ``type: template``) are skipped; unreadable notes are logged and skipped. A missing
    directory gives an empty list.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return []
    stories: list[StarStory] = []
    for path in sorted(directory.glob("*.md")):
        if path.name.startswith(("_", ".")) or not path.is_file():
            continue
        try:
            note = read_note(path)
        except (SchemaValidationError, VaultError) as err:
            logger.warning("Skipping unreadable STAR note %s (%s)", path.name, err.code)
            continue
        meta = note.metadata
        if str(meta.get("type", "")).strip() != "star":
            continue
        stories.append(
            StarStory(
                path=path,
                title=single_line(str(meta.get("title") or path.stem)),
                competencies=_str_list(meta.get("competencies")),
                tags=_str_list(meta.get("tags")),
                source_fact_ids=_str_list(meta.get("source_fact_ids")),
                situation=_section(note.content, "Situation"),
                task=_section(note.content, "Task"),
                action=_section(note.content, "Action"),
                result=_section(note.content, "Result"),
            )
        )
    return stories


# ── values ──────────────────────────────────────────────────────────────────────────────────


class CompanyValue(BaseModel):
    """One company value / competency a behavioural interview probes.

    ``keywords`` (English + Chinese, case-insensitive substrings) are looked for in story text;
    ``aliases`` are competency keys that count as this value; ``story_idea`` is what to write
    when no story covers it.
    """

    key: str
    name: str
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    story_idea: str = ""

    @property
    def match_keys(self) -> set[str]:
        """The key and the aliases, normalised."""
        return {normalize_key(self.key), *(normalize_key(a) for a in self.aliases)}


def _v(  # noqa: PLR0917 - table-like constructor for the value tables
    key: str,
    name: str,
    description: str,
    keywords: str,
    idea: str,
    aliases: str = "",
) -> CompanyValue:
    return CompanyValue(
        key=key,
        name=name,
        description=description,
        keywords=[k.strip() for k in keywords.split(",") if k.strip()],
        aliases=[a.strip() for a in aliases.split(",") if a.strip()],
        story_idea=idea,
    )


_AMAZON_LP: tuple[CompanyValue, ...] = (
    _v(
        "customer-obsession",
        "Customer Obsession",
        "从客户出发，赢得并保持客户信任。",
        "customer, user, merchant, client, 客户, 用户, 商户, 体验",
        "一次你从客户 / 用户视角出发改变方案的经历，最好有客户反馈或指标变化",
        "customer, customer-focus, customer-first",
    ),
    _v(
        "ownership",
        "Ownership",
        "像主人一样思考，不说“那不是我的工作”。",
        "owner, ownership, end-to-end, on-call, took over, 负责, 牵头, 主动, 没有人负责, 值班",
        "一次你主动接手没人负责的问题、并对结果负责到底的经历",
        "owner, accountability",
    ),
    _v(
        "invent-and-simplify",
        "Invent and Simplify",
        "创新并简化，不怕被误解。",
        "simplify, simpler, prototype, automate, innovat, 简化, 原型, 自动化, 创新, 折中方案",
        "一次你用更简单或全新的办法解决老问题的经历（讲清楚旧方案为什么复杂）",
        "innovation, simplify",
    ),
    _v(
        "are-right-a-lot",
        "Are Right, A Lot",
        "判断力强，主动寻找不同观点。",
        "judgment, decision, trade-off, tradeoff, alternatives, 判断, 决策, 取舍, 备选方案",
        "一次你在信息不全时做出关键判断、事后被证明正确（或及时纠正）的经历",
        "judgment, decision-making",
    ),
    _v(
        "learn-and-be-curious",
        "Learn and Be Curious",
        "不断学习，好奇心驱动改进。",
        "learn, learned, curious, new technology, 学到, 学习, 体会, 好奇, 复盘",
        "一次你为解决问题快速学会一门新技术或新领域的经历",
        "learning, curiosity, growth-mindset",
    ),
    _v(
        "hire-and-develop-the-best",
        "Hire and Develop the Best",
        "提高招聘标准，培养人才。",
        "mentor, coach, hire, onboard, junior, interview, 指导, 带新人, 初级工程师, 设计评审, 培养",
        "一次你带新人或辅导同事、让对方明显成长的经历（讲清楚你具体做了什么）",
        "mentoring, mentorship, develop-others",
    ),
    _v(
        "insist-on-the-highest-standards",
        "Insist on the Highest Standards",
        "坚持高标准，问题不放过。",
        "quality, standard, bar, postmortem, checklist, review, "
        "zero, 质量, 标准, 检查清单, 评审, 零事故",
        "一次你拒绝“差不多就行”、把质量标准提上去并落实成流程的经历",
        "insist-on-highest-standards, highest-standards, quality",
    ),
    _v(
        "think-big",
        "Think Big",
        "提出大胆方向，激发结果。",
        "vision, long-term, platform, roadmap, adopted, template, 愿景, 长期, 平台, 推广, 参考模板",
        "一次你提出超出本组范围的方案、后来被更多团队采用的经历",
        "vision, strategic-thinking",
    ),
    _v(
        "bias-for-action",
        "Bias for Action",
        "速度很重要，可逆的决定不必过度研究。",
        "quickly, deadline, urgent, weeks, immediately, rollback, "
        "快速, 截止, 立即, 当晚, 回滚, 7 周",
        "一次你在时间很紧的情况下先动手、用可回滚的小步推进的经历",
        "urgency, speed",
    ),
    _v(
        "frugality",
        "Frugality",
        "用更少资源完成更多。",
        "cost, budget, saving, efficient, cheaper, 成本, 节省, 预算, 资源",
        "一次你在资源有限时（人、预算、机器）达成目标或明显降低成本的经历",
        "cost-awareness",
    ),
    _v(
        "earn-trust",
        "Earn Trust",
        "倾听，坦诚，尊重他人，勇于自我批评。",
        "trust, transparent, admitted, candid, feedback, "
        "apolog, 信任, 坦诚, 如实, 说明情况, 主动联系",
        "一次你主动承认错误、或在跨团队合作中通过坦诚沟通赢得信任的经历",
        "trust, integrity, transparency",
    ),
    _v(
        "dive-deep",
        "Dive Deep",
        "深入细节，数据和直觉不一致时追根究底。",
        "root cause, profiling, metrics, debug, data, latency, 根因, 定位, 数据, 瓶颈, 压测, 复盘",
        "一次你通过数据或深入排查找到别人没发现的根因的经历",
        "root-cause, analytical, technical-depth",
    ),
    _v(
        "have-backbone",
        "Have Backbone; Disagree and Commit",
        "有理有据地提出异议，决定后全力投入。",
        "disagree, pushed back, conflict, commit, convinced, 分歧, 坚持, 反对, 僵持, 说服",
        "一次你有理有据地反对多数意见（或上级）、之后无论结果都全力执行的经历",
        "have-backbone-disagree-and-commit, disagree-and-commit, conflict",
    ),
    _v(
        "deliver-results",
        "Deliver Results",
        "聚焦关键结果，按时高质量交付。",
        "delivered, shipped, on time, result, milestone, launch, 按时, 交付, 上线, 结果, 达成",
        "一次你在压力下按时交付关键结果、并且结果可以用数字衡量的经历",
        "results, execution, delivery",
    ),
    _v(
        "strive-to-be-earths-best-employer",
        "Strive to be Earth's Best Employer",
        "为团队创造更安全、更有成长的环境。",
        "team, wellbeing, inclusive, growth, morale, burnout, 团队, 成长, 包容, 士气",
        "一次你改善团队工作方式或氛围（减少值班负担、帮助同事成长）的经历",
        "earths-best-employer, team-culture",
    ),
    _v(
        "success-and-scale-bring-broad-responsibility",
        "Success and Scale Bring Broad Responsibility",
        "规模越大责任越大，考虑决策的更广泛影响。",
        "impact, community, responsibility, compliance, privacy, "
        "security, 影响, 责任, 合规, 隐私, 安全",
        "一次你考虑到方案对用户、社会或合规的更广泛影响并做出调整的经历",
        "broad-responsibility, responsibility",
    ),
)

_GOOGLE: tuple[CompanyValue, ...] = (
    _v(
        "googleyness",
        "Googleyness",
        "谦逊、协作、能在模糊中前进、乐于接受反馈。",
        "humble, collaborat, ambiguity, feedback, failure, mistake, "
        "谦逊, 协作, 反馈, 失败, 复盘, 承认",
        "一次你在团队里放下自我、接受反馈或从失败中改进的经历",
        "earn-trust, learn-and-be-curious, collaboration, culture-fit, learning-from-failure",
    ),
    _v(
        "general-cognitive-ability",
        "General Cognitive Ability",
        "拆解复杂问题、用数据推理。",
        "analy, root cause, data, trade-off, hypothesis, profiling, 拆解, 根因, 数据, 取舍, 定位",
        "一次你把一个模糊的复杂问题拆开、用数据一步步找到答案的经历",
        "dive-deep, are-right-a-lot, invent-and-simplify, problem-solving, analytical",
    ),
    _v(
        "leadership",
        "Leadership",
        "没有头衔时也能推动事情、带动他人（emergent leadership）。",
        "led, lead, mentor, influence, align, rfc, 牵头, 带领, 指导, 说服, 推动",
        "一次你没有正式职权、却推动多个人或团队达成一致的经历",
        "ownership, think-big, hire-and-develop-the-best, leadership, have-backbone",
    ),
    _v(
        "role-related-knowledge",
        "Role-related Knowledge",
        "与岗位直接相关的技术深度和经验。",
        "architecture, design, scal, kafka, latency, throughput, 架构, 设计, 扩容, 延迟, 吞吐",
        "一次最能体现你与这个岗位技术方向相关深度的项目（讲清楚你的设计取舍）",
        "technical-depth, deliver-results, architecture, insist-on-the-highest-standards",
    ),
)

_META: tuple[CompanyValue, ...] = (
    _v(
        "move-fast",
        "Move Fast",
        "快速行动，快速学习。",
        "fast, quickly, iterate, ship, weeks, deadline, 快速, 迭代, 上线, 周, 截止",
        "一次你用小步快跑在很短时间内交付、并根据反馈迭代的经历",
        "bias-for-action, deliver-results, speed",
    ),
    _v(
        "focus-on-long-term-impact",
        "Focus on Long-Term Impact",
        "关注长期影响，而不只是短期结果。",
        "long-term, impact, platform, adopted, sustainable, 长期, 影响, 推广, 模板, 平台",
        "一次你为了长期收益放弃短期捷径（例如还技术债、做平台化）的经历",
        "think-big, ownership, long-term-impact",
    ),
    _v(
        "build-awesome-things",
        "Build Awesome Things",
        "做出让人惊喜的高质量产品与系统。",
        "build, design, architecture, quality, redesign, 设计, 架构, 重构, 质量",
        "一次你从零设计或重构出高质量系统、并被用户 / 同事认可的经历",
        "invent-and-simplify, insist-on-the-highest-standards, technical-depth",
    ),
    _v(
        "live-in-the-future",
        "Live in the Future",
        "为未来构建，拥抱新技术和新工作方式。",
        "future, new technology, innovation, migrate, adopt, 未来, 新技术, 迁移, 创新",
        "一次你推动团队采用新技术或新工作方式、并解决迁移风险的经历",
        "think-big, learn-and-be-curious, innovation",
    ),
    _v(
        "be-direct-and-respect-your-colleagues",
        "Be Direct and Respect Your Colleagues",
        "直接坦诚地沟通，同时尊重同事。",
        "direct, feedback, disagree, conflict, 1:1, candid, 直接, 分歧, 反馈, 1 对 1, 坦诚",
        "一次你直接而尊重地提出不同意见、并把关系维护得更好的经历",
        "have-backbone, earn-trust, conflict, be-direct",
    ),
    _v(
        "meta-metamates-me",
        "Meta, Metamates, Me",
        "公司和团队优先，再到个人。",
        "team, mentor, help, together, unblock, 团队, 帮助, 指导, 一起, 支持",
        "一次你把团队目标放在个人目标之前（例如帮别的组解围）的经历",
        "hire-and-develop-the-best, collaboration, teamwork",
    ),
)

_GENERIC: tuple[CompanyValue, ...] = (
    _v(
        "ownership",
        "Ownership",
        "主动负责，把事情做到底。",
        "owner, ownership, end-to-end, on-call, 负责, 牵头, 主动, 值班",
        "一次你主动接手没人负责的问题、并对结果负责到底的经历",
        "accountability, owner",
    ),
    _v(
        "collaboration",
        "Collaboration & Conflict",
        "跨团队协作，处理分歧。",
        "team, cross-team, conflict, disagree, align, 协作, 跨团队, 分歧, 说服, 僵持",
        "一次你与其他团队意见不一致、最终用数据或折中方案达成一致的经历",
        "have-backbone, earn-trust, cross-team, teamwork, conflict, disagree-and-commit",
    ),
    _v(
        "customer-focus",
        "Customer Focus",
        "从客户和用户出发做决定。",
        "customer, user, merchant, client, 客户, 用户, 商户",
        "一次你从客户 / 用户视角出发改变方案的经历，最好有客户反馈或指标变化",
        "customer-obsession, customer, customer-first",
    ),
    _v(
        "technical-depth",
        "Technical Depth",
        "深入技术细节，找到根因并做出好的设计取舍。",
        "root cause, profiling, architecture, design, latency, 根因, 架构, 设计, 瓶颈, 延迟",
        "一次最能体现你技术深度的设计或排障经历（讲清楚取舍与数据）",
        "dive-deep, invent-and-simplify, architecture, role-related-knowledge",
    ),
    _v(
        "deliver-results",
        "Delivering under Pressure",
        "在压力和截止日期下交付结果。",
        "deadline, delivered, shipped, on time, weeks, 截止, 交付, 上线, 按时, 周",
        "一次你在很紧的截止日期前交付关键结果的经历（结果用数字说明）",
        "deliver-results, bias-for-action, move-fast, deadline",
    ),
    _v(
        "learning-from-failure",
        "Learning from Failure",
        "坦然面对失败，并把教训变成改进。",
        "fail, mistake, incident, postmortem, rollback, 失败, 事故, 复盘, 回滚, 教训",
        "一次你犯错或失败后如实复盘、并推动落地改进的经历",
        "learn-and-be-curious, failure, insist-on-the-highest-standards",
    ),
    _v(
        "leadership",
        "Leadership & Influence",
        "没有职权时也能带动他人。",
        "led, mentor, influence, rfc, align, 牵头, 带领, 指导, 说服, 推动",
        "一次你没有正式职权、却带动团队或其他团队一起推进的经历",
        "think-big, hire-and-develop-the-best, leadership, mentoring",
    ),
    _v(
        "ambiguity",
        "Dealing with Ambiguity",
        "在信息不全、目标不清时推进。",
        "ambiguous, unclear, uncertain, no owner, 不明确, 没有人负责, 模糊, 不确定",
        "一次目标或需求不清楚、你先澄清问题再推进的经历",
        "are-right-a-lot, ambiguity",
    ),
)

#: Value lists per framework key (``values_framework`` in a company note, §2.7).
VALUE_FRAMEWORKS: dict[str, tuple[CompanyValue, ...]] = {
    "amazon_lp": _AMAZON_LP,
    "google": _GOOGLE,
    "meta": _META,
    "generic": _GENERIC,
}
_FRAMEWORK_ALIASES = {
    "amazon": "amazon_lp",
    "lp": "amazon_lp",
    "leadership-principles": "amazon_lp",
}


def _framework_key(value: str) -> str | None:
    key = normalize_key(value).replace("-", "_")
    key = _FRAMEWORK_ALIASES.get(key.replace("_", "-"), key)
    return key if key in VALUE_FRAMEWORKS else None


def _known_value(key: str) -> CompanyValue | None:
    for values in VALUE_FRAMEWORKS.values():
        for value in values:
            if key in value.match_keys:
                return value
    return None


def _custom_values(raw: Any) -> list[CompanyValue]:
    """Values listed in a company note's ``values`` frontmatter (names or objects)."""
    items = raw if isinstance(raw, list) else []
    values: list[CompanyValue] = []
    for item in items:
        if isinstance(item, dict):
            name = single_line(str(item.get("name") or item.get("key") or ""))
            extra_keywords = _str_list(item.get("keywords"))
            description = single_line(str(item.get("description") or ""))
        else:
            name, extra_keywords, description = single_line(str(item)), [], ""
        if not name:
            continue
        key = normalize_key(name) or slugify(name)
        known = _known_value(key)
        keywords = [*(known.keywords if known else []), *extra_keywords]
        if not keywords:
            keywords = [word for word in re.split(r"[\s/,&]+", name.casefold()) if len(word) > 2]
        values.append(
            CompanyValue(
                key=key,
                name=name,
                description=description or (known.description if known else ""),
                keywords=keywords,
                aliases=sorted(known.match_keys - {key}) if known else [],
                story_idea=known.story_idea if known else f"一次能体现「{name}」的经历",
            )
        )
    return values


def framework_origin(company_note: CompanyNote | None, framework: str | None = None) -> str:
    """Why :func:`resolve_framework` picks its framework: a :data:`FRAMEWORK_SOURCE_LABELS` key."""
    if framework is not None:
        return "option"
    if company_note is None:
        return "default_no_note"
    if _custom_values((company_note.model_extra or {}).get("values")):
        return "company_values"
    raw = company_note.values_framework
    # A note that writes `values_framework: "generic"` (every note /scout creates) chose it: only
    # a note without the field (the model's default) gets 「公司笔记没有写」.
    if "values_framework" not in company_note.model_fields_set or not str(raw or "").strip():
        return "default_no_field"
    return "company_framework" if _framework_key(str(raw)) is not None else "default_unknown"


def resolve_framework(company_note: CompanyNote | None, framework: str | None = None) -> str:
    """The framework :func:`values_for` uses: a :data:`VALUE_FRAMEWORKS` key or ``custom``.

    Precedence: an explicit ``framework``; the company note's own ``values`` list (custom key
    ``values: [Ownership, Customer first]``) → ``custom``; its ``values_framework``; ``generic``.
    An unknown ``values_framework`` in a note falls back to ``generic`` (logged).

    Raises:
        ConfigError: an explicit ``framework`` is unknown.
    """
    if framework is not None:
        key = _framework_key(framework)
        if key is None:
            raise ConfigError(
                f"未知的价值观框架 `{framework}`。",
                why="可选：" + " / ".join(VALUE_FRAMEWORKS),
                fix="改用以上之一，例如 `--framework amazon_lp`。",
                code="unknown_framework",
                title="价值观框架不存在",
                details={"framework": framework, "choices": list(VALUE_FRAMEWORKS)},
            )
        return key
    if company_note is None:
        return "generic"
    if _custom_values((company_note.model_extra or {}).get("values")):
        return "custom"
    key = _framework_key(company_note.values_framework)
    if key is None:
        logger.warning(
            "Unknown values_framework %r in the company note; using generic.",
            company_note.values_framework,
        )
        return "generic"
    return key


def values_for(
    company_note: CompanyNote | None, framework: str | None = None
) -> list[CompanyValue]:
    """The values to map stories to (see :func:`resolve_framework` for the precedence).

    Custom ``values`` in the company note are matched to known values by name / key, so
    ``Customer Obsession`` gets the Amazon keywords and aliases; unknown names get keywords
    from their own words.

    Raises:
        ConfigError: an explicit ``framework`` is unknown.
    """
    key = resolve_framework(company_note, framework)
    if key == "custom" and company_note is not None:
        return _custom_values((company_note.model_extra or {}).get("values"))
    return list(VALUE_FRAMEWORKS[key])


# ── matching ────────────────────────────────────────────────────────────────────────────────


class StoryMatch(BaseModel):
    """One recommended story for a value: score 0–1, why, and a one-line telling hint."""

    story: str
    title: str
    score: float
    reasons: list[str] = Field(default_factory=list)
    hint: str = ""


class ValueMatch(BaseModel):
    """A value and its best stories (best first)."""

    value_key: str
    value_name: str
    stories: list[StoryMatch] = Field(default_factory=list)


class StarGap(BaseModel):
    """A value no story covers, with what to write."""

    value_key: str
    value_name: str
    suggestion: str


class StarMapping(BaseModel):
    """Result of :func:`match_stories` (``method`` = ``keyword`` or ``keyword+embedding``).

    ``framework_source`` says where the framework came from (:func:`framework_origin`).
    """

    framework: str = "generic"
    framework_source: str = "default_no_note"
    matches: list[ValueMatch] = Field(default_factory=list)
    gaps: list[StarGap] = Field(default_factory=list)
    method: str = "keyword"
    stories: int = 0
    notes: list[str] = Field(default_factory=list)

    @property
    def covered(self) -> int:
        """Number of values with at least one story."""
        return sum(1 for match in self.matches if match.stories)

    @property
    def total(self) -> int:
        """Number of values."""
        return len(self.matches)


@functools.lru_cache(maxsize=1024)
def _keyword_pattern(needle: str) -> re.Pattern[str]:
    """Chinese keywords match anywhere; English ones must start a word (≤ 3 letters: whole word)."""
    if _CJK_CHAR.search(needle):
        return re.compile(re.escape(needle))
    tail = r"(?![a-z0-9])" if len(needle) <= _WHOLE_WORD_MAX else ""
    return re.compile(rf"(?<![a-z0-9]){re.escape(needle)}{tail}")


def _has_keyword(keyword: str, folded: str) -> bool:
    needle = keyword.casefold().strip()
    return bool(needle) and _keyword_pattern(needle).search(folded) is not None


def _keyword_hits(value: CompanyValue, folded: str) -> list[str]:
    hits: list[str] = []
    for keyword in value.keywords:
        if keyword not in hits and _has_keyword(keyword, folded):
            hits.append(keyword)
    return hits


def _first_sentence(text: str) -> str:
    plain = single_line(re.sub(r"^\s*(?:\d+[.)]|[-*+])\s+", "", text, flags=re.MULTILINE))
    if not plain:
        return ""
    sentence = _SENTENCE_END.split(plain, maxsplit=1)[0]
    return sentence if len(sentence) <= _HINT_MAX else sentence[: _HINT_MAX - 1] + "…"


def _evidence(story: StarStory, hits: Sequence[str]) -> str:
    """The first Action / Result sentence that contains one of ``hits``."""
    for section in (story.action, story.result, story.task, story.situation):
        for sentence in _SENTENCE_END.split(single_line(section)):
            folded = sentence.casefold()
            if any(_has_keyword(hit, folded) for hit in hits):
                text = re.sub(r"^\s*(?:\d+[.)]|[-*+])\s+", "", sentence).strip()
                return text if len(text) <= _HINT_MAX else text[: _HINT_MAX - 1] + "…"
    return ""


def _hint(value: CompanyValue, story: StarStory, hits: Sequence[str]) -> str:
    """``重点讲：<evidence>；用结果收尾：<result>`` (the value itself is shown next to it)."""
    focus = (_evidence(story, hits) or _first_sentence(story.action)).rstrip("。.；;")
    result = _first_sentence(story.result).rstrip("。.；;")
    parts: list[str] = []
    if focus:
        parts.append(f"重点讲：{focus}")
    if result:
        parts.append(f"用结果收尾：{result}")
    return "；".join(parts) or f"讲清楚这个故事怎样体现 {value.name}"


def _keyword_score(value: CompanyValue, story: StarStory) -> tuple[float, list[str], list[str]]:
    keys = value.match_keys
    reasons: list[str] = []
    direct = normalize_key(value.key)
    comp = 0.0
    matched = sorted(story.keys & keys)
    if matched:
        comp = 1.0 if direct in story.keys else 0.8
        reasons.append("能力标签 " + "、".join(matched))
    tags = sorted(story.tag_keys & keys)
    if tags:
        comp = max(comp, 0.6)
        reasons.append("标签 " + "、".join(tags))
    hits = _keyword_hits(value, story.text().casefold())
    if hits:
        reasons.append("关键词 " + "、".join(hits[:4]))
    keyword = min(1.0, len(hits) / 4)
    return round(0.65 * comp + 0.35 * keyword, 4), reasons, hits


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return max(0.0, dot / norm) if norm else 0.0


def _embeddings(
    embed: Embedder, stories: Sequence[StarStory], values: Sequence[CompanyValue]
) -> tuple[list[list[float]], list[list[float]]]:
    texts = [story.text()[:4000] for story in stories]
    texts += [f"{v.name}: {v.description} {' '.join(v.keywords)}" for v in values]
    vectors = embed(texts)
    if len(vectors) != len(texts):
        msg = "embedding count mismatch"
        raise ValueError(msg)
    return vectors[: len(stories)], vectors[len(stories) :]


def match_stories(
    stories: Sequence[StarStory],
    values: Sequence[CompanyValue],
    *,
    embed: Embedder | None = None,
    min_score: float = 0.2,
    top_k: int = 2,
    framework: str = "generic",
    framework_source: str = "default_no_note",
) -> StarMapping:
    """Map stories to values; values without a story ≥ ``min_score`` become gaps.

    Keyword score = 0.65 × key match (competency key or alias 1.0 / 0.8, tag 0.6) + 0.35 ×
    keyword coverage (4 hits = full). With ``embed`` the final score is 0.6 × keyword score +
    0.4 × cosine similarity; if ``embed`` fails (budget, no key, bad answer) the keyword scores
    are kept and the reason goes to ``notes``.
    """
    method = "keyword"
    notes: list[str] = []
    story_vecs: list[list[float]] = []
    value_vecs: list[list[float]] = []
    if embed is not None and stories and values:
        try:
            story_vecs, value_vecs = _embeddings(embed, stories, values)
            method = "keyword+embedding"
        except (LandedError, ValueError, TypeError) as exc:
            reason = exc.what if isinstance(exc, LandedError) else type(exc).__name__
            notes.append(f"向量匹配不可用，已只用关键词匹配（{reason}）。")
    if not stories:
        notes.append(
            "01_Profile_Base/STAR_Stories/ 里还没有 type: star 的故事；"
            "复制「STAR_Template.md」开始写第一个。"
        )
    matches: list[ValueMatch] = []
    gaps: list[StarGap] = []
    for v_index, value in enumerate(values):
        scored: list[StoryMatch] = []
        for s_index, story in enumerate(stories):
            score, reasons, hits = _keyword_score(value, story)
            if value_vecs:
                similarity = _cosine(story_vecs[s_index], value_vecs[v_index])
                score = round(0.6 * score + 0.4 * similarity, 4)
                reasons.append(f"语义相似度 {similarity:.2f}")
            if score >= min_score:
                scored.append(
                    StoryMatch(
                        story=story.name,
                        title=story.title,
                        score=round(score, 2),
                        reasons=reasons,
                        hint=_hint(value, story, hits),
                    )
                )
        scored.sort(key=lambda m: (-m.score, m.story))
        matches.append(
            ValueMatch(value_key=value.key, value_name=value.name, stories=scored[:top_k])
        )
        if not scored:
            gaps.append(
                StarGap(
                    value_key=value.key,
                    value_name=value.name,
                    suggestion=(
                        f"补写{value.story_idea or '一次能体现这个价值观的经历'}。"
                        f"复制「STAR_Template.md」为「STAR_主题.md」，"
                        f"在 competencies 里写上 {value.key}。"
                    ),
                )
            )
    return StarMapping(
        framework=framework,
        framework_source=framework_source,
        matches=matches,
        gaps=gaps,
        method=method,
        stories=len(stories),
        notes=notes,
    )
