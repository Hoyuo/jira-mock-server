#!/usr/bin/env python3
"""문서의 상대 링크와 앵커가 살아 있는지 본다. scripts/check.sh 가 부른다. 표준 라이브러리만 쓴다.

    python3 scripts/check_links.py                 # README.md 와 docs/ 아래 모든 .md
    python3 scripts/check_links.py a.md docs/x.md   # 고른 파일만

- 외부 링크(http:, https:, mailto: 등)는 보지 않는다.
- 경로는 링크가 든 파일의 폴더 기준이다. 폴더를 가리켜도 된다(GitHub 이 폴더 목록을 보여 준다).
- 앵커는 GitHub 이 제목에 붙이는 id 와 비교한다(heading_slugs). .md 가 아닌 파일의 앵커는 보지 않는다.
- 펜스 코드 블록(``` 와 ~~~)과 인라인 코드 안의 링크는 링크가 아니다.

끊긴 링크가 있으면 "파일:줄: 링크 (이유)" 를 찍고 종료 코드 1.
"""

import os
import re
import sys
import unicodedata
from urllib.parse import unquote

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
INLINE_CODE_RE = re.compile(r"(`+)(.+?)\1")
# [텍스트](대상) 와 ![대체](대상). 대상 뒤의 "제목" 은 버린다. 텍스트 안의 [] 한 겹까지 받는다.
LINK_RE = re.compile(r"!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]\(\s*<?([^)\s>]*)>?(?:\s+\"[^\"]*\")?\s*\)")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def strip_inline_code(line, keep_text):
    """인라인 코드를 지운다. keep_text 면 백틱만 떼고 안의 글은 남긴다(제목 id 만들 때)."""
    return INLINE_CODE_RE.sub(lambda m: m.group(2).strip() if keep_text else " " * len(m.group(0)), line)


def iter_lines(text):
    """(줄 번호, 줄) 을 돌려준다. 펜스 코드 블록 안의 줄은 건너뛴다."""
    fence = None
    for no, line in enumerate(text.splitlines(), 1):
        m = FENCE_RE.match(line)
        if fence is None:
            if m:
                fence = m.group(1)
                continue
            yield no, line
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):].strip():
            fence = None


def heading_text(raw):
    """제목 줄이 화면에 보이는 글. 링크는 텍스트만, 인라인 코드는 백틱을 떼고, 태그와 * 는 지운다."""
    s = strip_inline_code(raw, keep_text=True)
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"<[^>]+>", "", s)
    return s.replace("*", "")


def slugify(text):
    """GitHub 의 제목 id: 소문자로 바꾸고, 글자·숫자·결합 문자·_·-·공백만 남기고, 공백을 - 로."""
    out = []
    for ch in text.strip().lower():
        cat = unicodedata.category(ch)
        if ch in " -" or cat[0] in "LMN" or cat == "Pc":
            out.append("-" if ch == " " else ch)
    return "".join(out)


def heading_slugs(text):
    """파일의 모든 제목 id. 같은 id 가 다시 나오면 GitHub 처럼 -1, -2 를 붙인다."""
    seen = {}
    slugs = set()
    for _, line in iter_lines(text):
        m = HEADING_RE.match(line)
        if not m:
            continue
        base = slugify(heading_text(m.group(2)))
        slug = base
        n = seen.get(base, 0)
        while slug in slugs:
            n += 1
            slug = f"{base}-{n}"
        seen[base] = n
        slugs.add(slug)
    return slugs


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def check_file(path, slug_cache):
    """끊긴 링크마다 (줄 번호, 링크, 이유) 를 돌려준다."""
    text = read(path)
    broken = []
    for no, line in iter_lines(text):
        for m in LINK_RE.finditer(strip_inline_code(line, keep_text=False)):
            target = m.group(1)
            if not target or SCHEME_RE.match(target) or target.startswith("//"):
                continue
            rel, _, frag = target.partition("#")
            rel, frag = unquote(rel), unquote(frag)
            dest = os.path.normpath(os.path.join(os.path.dirname(path), rel)) if rel else path
            if not os.path.exists(dest):
                broken.append((no, target, "파일 없음"))
                continue
            if not frag or not dest.endswith(".md") or os.path.isdir(dest):
                continue
            if dest not in slug_cache:
                slug_cache[dest] = heading_slugs(read(dest))
            if frag not in slug_cache[dest]:
                broken.append((no, target, "앵커 없음"))
    return broken


def default_files():
    files = [os.path.join(ROOT, "README.md")]
    for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, "docs")):
        dirnames.sort()
        files += [os.path.join(dirpath, f) for f in sorted(filenames) if f.endswith(".md")]
    return files


def main(argv):
    files = [os.path.abspath(a) for a in argv] or default_files()
    slug_cache = {}
    count = 0
    for path in files:
        for no, target, why in check_file(path, slug_cache):
            print(f"{os.path.relpath(path, ROOT)}:{no}: {target} ({why})")
            count += 1
    if count:
        print(f"끊긴 링크 {count}개", file=sys.stderr)
        return 1
    print(f"문서 {len(files)}개의 상대 링크와 앵커가 모두 살아 있음")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
