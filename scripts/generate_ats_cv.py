#!/usr/bin/env python3
"""
Convert a LinkedIn "Save to PDF" export into a clean, single-column,
ATS-friendly CV PDF ready for senior backend / remote applications.

Usage:
    python3 generate_ats_cv.py <input.pdf> <output.pdf> [--target-role "Role"]
"""
import argparse
import re
from pathlib import Path

import pdfplumber
from weasyprint import HTML

SIDEBAR_SPLIT_X = 190
MAX_HEADLINE_SEGMENTS = 5

DATE_RANGE_RE = re.compile(
    r"^[A-Za-z]+\s+\d{4}\s*-\s*(Present|[A-Za-z]+\s+\d{4})\s*\(.*\)\s*$"
)
YEARS_ONLY_RE = re.compile(r"^\d+\s+years?(\s+\d+\s+months?)?$")
PAGE_FOOTER_RE = re.compile(r"^Page \d+ of \d+$")
BULLET_PREFIX_RE = re.compile(r"^(?:[•●▪◦\-–—*]\s*)")
HIGHLIGHT_TITLE_RE = re.compile(r"^[A-Z][A-Za-z0-9 &/()-]{1,60}:\s+\S+")

STACK_LINE_RE = re.compile(
    r"^(?:Core\s+)?(?:Tech(?:nology)?\s+)?Stack(?:\s*&\s*Tools)?\s*:\s*(.*)$",
    re.IGNORECASE,
)
TECH_HEADER_RE = re.compile(
    r"^(?:🛠️\s*)?Tech(?:nology)?\s*Stack(?:\s*(?:&|and)\s*Tools)?\s*:?\s*$",
    re.IGNORECASE,
)

PRIORITY_TECH_ORDER = [
    "Go",
    "Golang",
    "Kafka",
    "PostgreSQL",
    "Temporal",
    "Redis",
    "Benthos",
    "ClickHouse",
    "Kubernetes",
    "GCP",
    "Docker",
    "TypeScript",
    "Gin",
    "Echo",
    "Vault",
    "Bitbucket Pipelines",
    "Unleash",
    "Prometheus",
    "Grafana",
    "Firestore",
    "Cloud Firestore",
    "Firebase",
    "Firebase Functions",
    "MongoDB",
    "MySQL",
    "Elasticsearch",
    "Vue.js",
    "PHP",
    "Laravel",
    "Alibaba Cloud",
    "Java",
]

EXCLUDED_SKILLS = {
    "deepseek",
    "chatgpt",
    "claude code",
    "eclipse",
    "swing",
}

KNOWN_TECH_TOKENS = PRIORITY_TECH_ORDER + ["JavaScript", "Node.js"]
TECH_TOKEN_SET = {t.lower() for t in KNOWN_TECH_TOKENS}


def clean_prose(text):
    text = (text or "").replace("&amp;", "&")
    text = re.sub(r"\bI worked I on\b", "I worked on", text)
    text = re.sub(r"\bshipped a e POS MVP\b", "shipped a POS MVP", text)
    text = re.sub(r"\bfinancial/\s*API\b", "financial/API", text)
    text = re.sub(r"\bcommerce/\s*supply-chain\b", "commerce / supply-chain", text)
    text = re.sub(r"\s*-\s*handling\s+daily\s+financial\s+settlement\s+workflows\s+across\s+thousands\s+of\s+branches\s*-\s*", ", handling daily financial settlement workflows across thousands of branches, ", text)
    text = re.sub(r"\s*-\s*open\s+to\s+", ", open to ", text)
    text = re.sub(r"([.!?])([A-Za-z])", r"\1 \2", text)
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"\s+([.,;:])", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def join_wrapped(buf, addition):
    addition = addition.strip()
    if not addition:
        return buf
    if buf.endswith("-") and addition[:1].islower():
        return buf + addition
    return f"{buf} {addition}" if buf else addition


def extract_columns(pdf_path):
    sidebar_lines, main_lines = [], []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            w, h = page.width, page.height
            left = page.crop((0, 0, SIDEBAR_SPLIT_X, h)).extract_text() or ""
            right = page.crop((SIDEBAR_SPLIT_X, 0, w, h)).extract_text() or ""
            for ln in left.splitlines():
                s = ln.strip()
                if s and not PAGE_FOOTER_RE.match(s):
                    sidebar_lines.append(s)
            for ln in right.splitlines():
                s = ln.strip()
                if s and not PAGE_FOOTER_RE.match(s):
                    main_lines.append(s)
    return sidebar_lines, main_lines


def split_sections(lines, headers):
    sections, current = {}, None
    header_set = {h.lower() for h in headers}
    for ln in lines:
        key = ln.strip().lower()
        if key in header_set:
            current = key
            sections[current] = []
        elif current:
            sections[current].append(ln.strip())
    return sections


def clean_link_item(item):
    cleaned = re.sub(r"\s*\((?:LinkedIn|Portfolio)\)\s*$", "", item, flags=re.IGNORECASE)
    return clean_prose(cleaned)


def parse_sidebar(lines):
    sections = split_sections(
        lines, ["Contact", "Top Skills", "Languages", "Certifications", "Honors-Awards"]
    )

    contact_lines = sections.get("contact", [])
    email = next((l for l in contact_lines if "@" in l), "")
    raw_links = []
    buf_link = ""
    for l in contact_lines:
        if l.startswith(("www.", "github.com", "linkedin.com", "http")):
            if buf_link:
                raw_links.append(clean_link_item(buf_link))
            buf_link = l
        elif buf_link and (l.startswith("(") or l.endswith(")")):
            buf_link = f"{buf_link} {l}"
    if buf_link:
        raw_links.append(clean_link_item(buf_link))

    def rejoin(raw_lines):
        items, buf = [], ""
        for l in raw_lines:
            open_parens = buf.count("(") - buf.count(")")
            if l.startswith("(") or l[:1].islower() or open_parens > 0:
                buf = join_wrapped(buf, l)
            else:
                if buf:
                    items.append(buf.strip())
                buf = l
        if buf:
            items.append(buf.strip())
        return items

    top_skills = rejoin(sections.get("top skills", []))
    languages = rejoin(sections.get("languages", []))
    return {
        "email": email,
        "links": raw_links,
        "top_skills": top_skills,
        "languages": languages,
    }


def parse_main(lines):
    try:
        summary_idx = next(i for i, l in enumerate(lines) if l.strip().lower() == "summary")
    except StopIteration:
        summary_idx = len(lines)

    header_block = lines[:summary_idx]
    name = header_block[0] if header_block else ""
    location = header_block[-1] if len(header_block) > 1 else ""
    headline_lines = header_block[1:-1] if len(header_block) > 2 else []
    headline_raw = clean_prose(" ".join(headline_lines))

    body = lines[summary_idx:]
    sections = split_sections(body, ["Summary", "Experience", "Education"])

    raw_summary = ""
    for l in sections.get("summary", []):
        raw_summary = join_wrapped(raw_summary, l)
    summary = build_concise_summary(clean_prose(raw_summary))

    edu_raw = []
    for l in sections.get("education", []):
        if not edu_raw or l[:1].islower():
            if edu_raw:
                edu_raw[-1] = join_wrapped(edu_raw[-1], l)
            else:
                edu_raw.append(l)
        else:
            edu_raw.append(l)

    return {
        "name": name,
        "headline_raw": headline_raw,
        "location": location,
        "summary": summary,
        "experience_lines": sections.get("experience", []),
        "education_lines": edu_raw,
    }


def build_concise_summary(raw_summary):
    """Condense a verbose profile summary into a crisp, high-signal 3-4 line CV summary."""
    if not raw_summary:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw_summary) if s.strip()]
    selected = []
    char_budget = 540
    for s in sentences:
        if s.lower().startswith("key highlights:"):
            continue
        if len(" ".join(selected + [s])) <= char_budget or not selected:
            selected.append(s)
        else:
            break
    return " ".join(selected).strip()


def clean_headline(headline_raw):
    segments = [s.strip(" |") for s in headline_raw.split("|") if s.strip(" |")]
    return " | ".join(segments[:MAX_HEADLINE_SEGMENTS])


def extract_tech_tokens(text):
    cleaned = clean_prose(text)
    if "·" in cleaned or "," in cleaned:
        return [p.strip() for p in re.split(r"[·,]", cleaned) if p.strip()]
    found = []
    for tok in sorted(KNOWN_TECH_TOKENS, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(tok)}(?!\w)", cleaned):
            found.append(tok)
    return found


def looks_like_tech_fragment(line):
    tokens = [t.strip(".,· ").lower() for t in line.split() if t.strip(".,· ")]
    if not tokens:
        return False
    tech_hits = sum(1 for t in tokens if t in TECH_TOKEN_SET)
    return tech_hits >= 1 and tech_hits / len(tokens) >= 0.4


def parse_experience(lines):
    date_idx = [i for i, l in enumerate(lines) if DATE_RANGE_RE.match(l)]
    roles = []

    def looks_like_company(line):
        if not line or line.endswith(".") or line[:1].islower():
            return False
        if STACK_LINE_RE.match(line) or TECH_HEADER_RE.match(line):
            return False
        if looks_like_tech_fragment(line):
            return False
        return True

    for n, d in enumerate(date_idx):
        title = lines[d - 1] if d - 1 >= 0 else ""
        back = d - 2
        company = ""
        if back >= 0 and YEARS_ONLY_RE.match(lines[back]):
            back -= 1
        if back >= 0 and looks_like_company(lines[back]):
            company = lines[back]
        elif roles:
            company = roles[-1]["company"]

        loc = lines[d + 1] if d + 1 < len(lines) else ""
        body_start = d + 2
        body_end = date_idx[n + 1] - 1 if n + 1 < len(date_idx) else len(lines)
        if n + 1 < len(date_idx):
            next_d = date_idx[n + 1]
            back2 = next_d - 2
            if back2 >= 0 and YEARS_ONLY_RE.match(lines[back2]):
                back2 -= 1
            body_end = min(body_end, back2)

        raw_body = [clean_prose(l) for l in lines[body_start:body_end] if l.strip()]

        bullets, tech = [], []
        buf = ""
        in_bullets = False
        in_tech = False

        for l in raw_body:
            if TECH_HEADER_RE.match(l):
                if buf:
                    bullets.append(clean_prose(buf))
                    buf = ""
                in_tech = True
                continue

            m_stack = STACK_LINE_RE.match(l)
            if m_stack:
                if buf:
                    bullets.append(clean_prose(buf))
                    buf = ""
                in_tech = True
                tech.extend(extract_tech_tokens(m_stack.group(1)))
                continue

            if in_tech:
                tech.extend(extract_tech_tokens(l))
                continue

            has_explicit_bullet = bool(BULLET_PREFIX_RE.match(l))
            stripped = BULLET_PREFIX_RE.sub("", l).strip()
            is_unbulleted_highlight = bool(HIGHLIGHT_TITLE_RE.match(stripped))

            if has_explicit_bullet or is_unbulleted_highlight:
                if buf:
                    bullets.append(clean_prose(buf))
                buf = stripped
                in_bullets = True
            elif in_bullets and buf:
                buf = join_wrapped(buf, stripped)

        if buf:
            bullets.append(clean_prose(buf))

        roles.append(
            {
                "company": company,
                "title": clean_prose(title),
                "dates": lines[d],
                "location": clean_prose(loc),
                "bullets": [b for b in bullets if b],
                "tech": tech,
            }
        )
    return roles


def build_skills(sidebar_skills, roles):
    collected = {}
    for s in [t for r in roles for t in r["tech"]] + sidebar_skills:
        cleaned = clean_prose(s)
        key = cleaned.lower().strip()
        if not key or key in EXCLUDED_SKILLS or len(cleaned) > 45:
            continue
        if key not in collected:
            collected[key] = cleaned

    ordered = []
    used_keys = set()

    for pref in PRIORITY_TECH_ORDER:
        k = pref.lower()
        if k in collected and k not in used_keys:
            ordered.append(collected[k])
            used_keys.add(k)

    for k, val in collected.items():
        if k not in used_keys:
            ordered.append(val)
            used_keys.add(k)

    return ordered


def render_html(data, target_role=""):
    def esc(s):
        return (
            (s or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    roles_html = ""
    for r in data["roles"]:
        bullets_html = "".join(f"<li>{esc(b)}</li>" for b in r["bullets"])
        roles_html += f"""
        <div class="role">
          <div class="role-line"><span class="company">{esc(r['company'])}</span> &mdash; {esc(r['title'])}</div>
          <div class="meta">{esc(r['dates'])} | {esc(r['location'])}</div>
          <ul>{bullets_html}</ul>
        </div>
        """

    education_html = "<br>".join(esc(l) for l in data["education_lines"])
    languages_html = ", ".join(esc(l) for l in data["languages"])
    skills_html = ", ".join(esc(s) for s in data["skills"])
    links_html = " | ".join(esc(l) for l in data["links"])
    target_note = (
        f'<div class="target">Target role: {esc(target_role)}</div>'
        if target_role
        else ""
    )

    return f"""<!doctype html>
<html><head><meta charset="utf-8">
<style>
  @page {{ size: A4; margin: 1.5cm 1.8cm; }}
  body {{ font-family: Arial, Helvetica, sans-serif; font-size: 9.8pt; color: #111; line-height: 1.32; }}
  h1 {{ font-size: 17.5pt; margin: 0 0 2px 0; }}
  .headline {{ font-size: 10pt; color: #333; margin: 0 0 2px 0; }}
  .contact {{ font-size: 8.8pt; color: #333; margin-bottom: 8px; }}
  h2 {{ font-size: 11pt; text-transform: uppercase; letter-spacing: 0.5px;
        border-bottom: 1px solid #999; margin: 10px 0 5px 0; padding-bottom: 2px; }}
  p {{ margin: 0 0 4px 0; }}
  .role {{ margin-bottom: 8px; break-inside: avoid; }}
  .role-line {{ font-weight: bold; }}
  .meta {{ color: #555; font-size: 8.8pt; margin-bottom: 2px; }}
  ul {{ margin: 2px 0 0 16px; padding: 0; }}
  li {{ margin-bottom: 1.5px; }}
  .target {{ font-size: 8.8pt; color: #666; font-style: italic; margin-bottom: 6px; }}
</style></head>
<body>
  <h1>{esc(data['name'])}</h1>
  <div class="headline">{esc(data['headline'])}</div>
  <div class="contact">{esc(data['location'])}{' | ' + esc(data['email']) if data['email'] else ''}{' | ' + links_html if links_html else ''}</div>
  {target_note}

  <h2>Summary</h2>
  <p>{esc(data['summary'])}</p>

  <h2>Core Stack &amp; Skills</h2>
  <p>{skills_html}</p>

  <h2>Experience</h2>
  {roles_html}

  <h2>Education</h2>
  <p>{education_html}</p>

  {"<h2>Languages</h2><p>" + languages_html + "</p>" if languages_html else ""}
</body></html>"""


def main():
    parser = argparse.ArgumentParser(description="Generate ATS-friendly CV PDF from LinkedIn PDF.")
    parser.add_argument("input_pdf", help="Path to LinkedIn PDF export")
    parser.add_argument("output_pdf", help="Path to output ATS CV PDF")
    parser.add_argument("--target-role", default="", help="Optional target role label")
    args = parser.parse_args()

    sidebar_lines, main_lines = extract_columns(args.input_pdf)
    sidebar = parse_sidebar(sidebar_lines)
    main = parse_main(main_lines)
    roles = parse_experience(main["experience_lines"])

    data = {
        "name": clean_prose(main["name"]),
        "headline": clean_headline(main["headline_raw"]),
        "location": clean_prose(main["location"]),
        "email": sidebar["email"],
        "links": sidebar["links"],
        "summary": main["summary"],
        "skills": build_skills(sidebar["top_skills"], roles),
        "roles": roles,
        "education_lines": main["education_lines"],
        "languages": sidebar["languages"],
    }

    html = render_html(data, args.target_role)
    Path(args.output_pdf).parent.mkdir(parents=True, exist_ok=True)
    HTML(string=html).write_pdf(args.output_pdf)
    print(f"Wrote {args.output_pdf}")


if __name__ == "__main__":
    main()
