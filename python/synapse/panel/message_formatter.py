"""Format real conversation content for the native Soft Editorial transcript.

Sea-green identifies YOU, coral identifies SYNAPSE, and body copy stays neutral.
The assistant has an open reading column; only user turns carry a leading rule.
The formatter stays pure so it can run on the existing background worker.
"""

import base64
import binascii
import html
import re
from urllib.parse import urlsplit


class TrustedHtml(str):
    """Explicit opt-in for HTML authored by application code, never model prose."""

# -- Design tokens — the vendored single source of truth.
#    The literal fallback that used to sit behind this import is gone. It held
#    a full second copy of the palette, and a copy drifts: it was written when
#    these values were current and had no way to follow the seeded ramp, so on
#    any host but the default it painted the WRONG greys while reporting
#    success. One authority means one, including in the degraded path.
from synapse.panel.designsystem import tokens as _t

_SIGNAL      = _t.SIGNAL          # the accent: actions, chips, the artist
_TEXT        = _t.TEXT_PRIMARY    # agent voice / body
_TEXT_BRIGHT = _t.TEXT_BRIGHT     # human voice (emphasis)
_TEXT_DIM    = _t.TEXT_TERTIARY   # system lines / captions / timestamps
# Speaker identity is independent of model selection and connection status.
_SPEAKER = {"YOU": _t.CHAT_USER, "SYNAPSE": _t.CHAT_ASSISTANT}
_GROUND      = _t.GROUND          # chip + code-block inset
_LINE        = _t.GRAPHITE        # hairline borders
_ERROR       = _t.ERROR
_WARNING     = _t.WARN
_SUCCESS     = _t.GROW
_BODY_PX     = _t.SIZE_BODY
_SMALL_PX    = _t.SIZE_SMALL
_LABEL_PX    = _t.SIZE_LABEL
# Dialogue rhythm. 1.5x the previous values, because the chat read tight.
#
# The obvious lever - line-height:150% - was already in this file, marked
# "best-effort", and it has never done anything: QTextDocument's HTML subset
# does not implement CSS line-height. I then tried QTextBlockFormat with
# ProportionalHeight three ways, measured each, and the document height came
# back IDENTICAL at 1.0 and 1.5 every time. Qt is not giving us intra-paragraph
# leading in a QTextEdit, and no amount of restating it will.
#
# BLOCK MARGINS Qt does honour, and they are most of what "tight" actually
# means in a dialogue: the air BETWEEN turns, not between wrapped lines. So the
# rhythm is bought where the mechanism is real rather than where the CSS
# analogy suggested.
# Both margins are LIVE inputs to the ruled-turn HTML (format_user_message /
# format_synapse_message); chat_display._apply_turn_rhythm then overrides the
# TOP margin per block from rhythm.ROLE_GAPS, so the bottom margin is theirs
# and the top is the rhythm module's. (PNL-L1, 2026-09-21: not dead code.)
_GROUP_MARGIN_Y = _t.SPACE_LG           # 24 - between speakers (was SPACE_MD 16)
_MSG_MARGIN_Y   = _t.SPACE_SM           # 8  - between a speaker's own lines (was 4)
_TIMESTAMP_SZ   = _t.SIZE_LABEL
# Markdown heading levels -> (size token, weight token). PNL-L1 (2026-09-21).
_HEADING_TYPE = {
    1: (_t.SIZE_TITLE, _t.WEIGHT_BOLD),
    2: (_t.SIZE_BODY,  _t.WEIGHT_BOLD),
    3: (_t.SIZE_BODY,  _t.WEIGHT_MEDIUM),
}

# Monospace font stack for genuine code/paths — the panel's ONE mono: the
# designed Space Mono chain the chrome already runs on. CRIT.md 2026-09-15 #13
# (P2 · one mono): this was a host stack ('Consolas', 'Courier New'), off-token
# against TYPE_ROLES["code"] = FONT_MONO_CSS (tokens.py:376), so the transcript
# and the chrome were two type systems. If the transcript genuinely needs a
# different code face, that is a token change, not a change here.
# Body/prose carry no family (inherit).
#
# ESCAPED for the attribute it lands in (DES-D01, 2026-10-08). The stack
# quotes its family names ("Space Mono", ...) and every consumer below puts
# it inside a double-quoted style="..." attribute, so the raw stack ended
# the attribute at 'font-family:' -- Qt dropped the family AND everything
# after it (font-size, white-space) and code fell back to the generic
# 'monospace' face. Measured offscreen on hython 22.0.400; pinned by
# tests/panel/test_code_font_family_qt.py. Qt decodes &quot; inside the
# attribute, which is how the speaker timestamp already got Space Mono.
_MONO = html.escape(_t.FONT_MONO_CSS, quote=True)

# Regex patterns
_CODE_BLOCK_RE = re.compile(r"```(\w*)\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
# Houdini node-network roots + the USD prim roots the comp surfaces as artifacts
# (/materials/AMD/Dark_Glass, /Render/Products/...). Curated, not a catch-all,
# so prose slashes don't accidentally become chips.
# Node names may hold "." and "-" too, so the pattern takes the whole run and
# _split_node_path decides what of it is a path. In the middle of a longer path
# ($HIP/geo/a.bgeo) there is no node.
_ROOTS = r"(?:obj|out|stage|shop|mat|ch|tasks|vex|materials|Render|World|cameras|lights|geo)"
_NODE_PATH_RE = re.compile(r"((?<![\w./\-])/%s/[\w/.\-]+)" % _ROOTS)
#: "-" between two paths, as in /obj/a-/obj/b. One run of the pattern holds both.
_JOINED_RE = re.compile(r"-(?=/%s/)" % _ROOTS)


def _split_node_path(run, after=""):
    """``(path, rest)`` of what the pattern caught, with ``after`` the text behind it.

    No path when it can't be told where the name ends: a link then would lead to another node.
    """
    path = run.rstrip(".")                          # the end of a sentence
    if path.endswith("-") and after.startswith(">"):    # an arrow, as /obj/a->/obj/b
        path = path[:-1]
    if re.match(r":\w", after):
        head, _, last = path.rpartition("/")        # a USD setting, as x.inputs:base_color
        name = last.partition(".")[0]
        return ("%s/%s" % (head, name), run[len(head) + 1 + len(name):]) if name != last else ("", run)
    if path.endswith("-") or "--" in path or ".." in path or after[:1] in tuple("[{<@#"):
        return "", run
    return path, run[len(path):]
_LIST_ITEM_RE = re.compile(r"^[\-\*]\s+(.+)$", re.MULTILINE)


def _scale(px, font_scale=1.0):
    """Scale a TEXT pixel size by font_scale, return int.

    Floored at ``tokens.FONT_FLOOR_PX``, the same floor
    ``chat_display._set_document_font`` applies to the document font
    (PNL-L1, 2026-09-21). Every call site is a font-size; margins and
    padding never pass through here, so the floor touches text only."""
    return max(_t.FONT_FLOOR_PX, int(round(px * font_scale)))


def _status_prefix(status):
    """Return a colored Unicode dot for status strings (the only place status
    hues appear — body copy stays neutral)."""
    if status in ("ok", "success"):
        return '<span style="color:{c}">&#9679;</span> '.format(c=_SUCCESS)
    if status in ("warning", "warn"):
        return '<span style="color:{c}">&#9679;</span> '.format(c=_WARNING)
    if status in ("error", "fail"):
        return '<span style="color:{c}">&#9679;</span> '.format(c=_ERROR)
    return ""


# The Copy control on a fenced block (Joe, 2026-10-07: "a COPY button the way
# Claude Desktop has one", so an artist can paste a snippet into a parameter by
# hand). The code rides IN the href: this module runs on the format worker
# thread and transcripts are re-rendered on reload, so a registry keyed by id
# would be one more thing to keep alive across both. URL-safe base64 with the
# padding dropped keeps the payload inside [A-Za-z0-9_-], which QUrl has no
# reason to normalise on the way back to ChatDisplay._on_anchor_clicked.
COPY_SCHEME = "synapse-copy:"
_COPY_PAYLOAD_RE = re.compile(r"[A-Za-z0-9_-]*")


def copy_href(code):
    """The ``synapse-copy:`` href that carries *code* verbatim."""
    # surrogatepass (both directions): a lone surrogate in model output must
    # not raise here -- the formatter would take the whole reply down with it.
    raw = base64.urlsafe_b64encode(
        str(code).encode("utf-8", "surrogatepass")).decode("ascii")
    return COPY_SCHEME + raw.rstrip("=")


#: "Save it" under a line that was not saved: the line rides in the link, as above.
KEEP_SCHEME = "synapse-keep:"


def format_save_link(line, words, font_scale=1.0):
    return '<a href="%s" style="color:%s; font-size:%dpx;">%s</a>' % (
        html.escape(KEEP_SCHEME + copy_href(line)[len(COPY_SCHEME):], quote=True), _SIGNAL, _scale(_SMALL_PX, font_scale), html.escape(words))


def decode_copy_href(href):
    """The code a ``synapse-copy:`` href carries, or None if it is not one.

    Pure, so the click path is testable without Qt. Anything malformed -- wrong
    scheme, a character outside the URL-safe alphabet, an impossible length,
    bytes that are not UTF-8 -- returns None rather than raising."""
    if not isinstance(href, str) or not href.startswith(COPY_SCHEME):
        return None
    body = href[len(COPY_SCHEME):]
    if not _COPY_PAYLOAD_RE.fullmatch(body):
        return None
    try:
        data = base64.b64decode(body + "=" * (-len(body) % 4),
                                altchars=b"-_", validate=True)
        return data.decode("utf-8", "surrogatepass")
    except (binascii.Error, ValueError):
        return None


def _format_code_block(match, font_scale=1.0):
    """Render a fenced code block as a quiet inset (no heavy chrome).

    The header row carries the language label on the left and a quiet Copy
    control on the right. Qt rich text has no flex, so the row is a one-row,
    two-cell table carrying the inset's GROUND itself. It sits BEFORE the
    div, not inside it: a table as a div's first child makes Qt open an empty
    block ahead of it, which painted as a blank GROUND band (measured
    offscreen, 2026-10-07). The copied text is the code as written --
    indentation, tabs and trailing spaces intact -- minus only the newline
    before the closing fence.
    """
    lang = match.group(1) or ""
    source = match.group(2)
    if source.endswith("\r\n"):
        source = source[:-2]
    elif source.endswith("\n"):
        source = source[:-1]
    code = html.escape(match.group(2).rstrip())
    sz = _scale(_SMALL_PX, font_scale)
    lang_label = ""
    if lang:
        lang_label = (
            '<span style="color:{dim}; font-size:{sz}px; '
            'font-family:{mono};">{lang}</span>'
        ).format(dim=_TEXT_DIM, sz=sz, mono=_MONO, lang=html.escape(lang))
    copy_control = (
        '<a href="{href}" style="text-decoration:none;">'
        '<span style="color:{dim}; font-size:{sz}px;">Copy</span></a>'
    ).format(href=html.escape(copy_href(source), quote=True), dim=_TEXT_DIM, sz=sz)
    header = (
        '<table border="0" cellspacing="0" cellpadding="0" width="100%" '
        'bgcolor="{bg}" style="margin:6px 0 0 0;"><tr>'
        "<td>{label}</td>"
        '<td align="right">{copy}</td>'
        "</tr></table>"
    ).format(bg=_GROUND, label=lang_label, copy=copy_control)
    return header + (
        '<div style="background:{bg}; padding:10px; margin:0 0 6px 0;">'
        '<pre style="margin:0; color:{fg}; font-family:{mono}; '
        'font-size:{sz}px; white-space:pre-wrap;">{code}</pre>'
        "</div>"
    ).format(
        bg=_GROUND, fg=_TEXT, mono=_MONO, sz=sz, code=code,
    )


def _format_inline_code(match, font_scale=1.0):
    """Render `inline code` as mono text — a thing named in the line, no bubble.
    A node's path is a link, as it is without the backticks. Blue is for what a click
    works on, so any other code is only brighter than the words around it."""
    named = _NODE_PATH_RE.fullmatch(match.group(1))
    if named and _split_node_path(named.group(1)) == (named.group(1), ""):
        return _format_node_path(named.group(1), font_scale)
    code = html.escape(match.group(1))
    return (
        '<code style="color:{fg}; font-family:{mono}; font-size:{sz}px;">'
        "{code}</code>"
    ).format(
        fg=_TEXT_BRIGHT, mono=_MONO, sz=_scale(_SMALL_PX, font_scale), code=code,
    )


def _format_node_path(path, font_scale=1.0, signed=None):
    """Render a Houdini node path as a clickable **artifact chip** — a node
    mark + the mono path, a thing rather than a sentence fragment. The
    ``node:`` href keeps click-to-locate (ChatDisplay.node_clicked) intact.
    ``signed`` (v9 comp) appends a quiet ``· signed <model>`` authorship
    suffix inside the chip — display-only, once per message."""
    sz = _scale(_SMALL_PX, font_scale)
    note = ""
    if signed:
        note = (
            '&#160;&#183;&#160;<span style="color:{dim}; '
            'font-size:{ssz}px;">signed {who}</span>'
        ).format(dim=_TEXT_DIM, ssz=_scale(_SMALL_PX, font_scale),
                 who=html.escape(str(signed)))
    return (
        '<a href="node:{path}" style="text-decoration:none;">'
        '<span style="background:{bg}; font-family:{mono}; font-size:{sz}px;">'
        '<span style="color:{mark};">&#9642;</span> '
        '<span style="color:{fg};">{path}</span>'
        "{note}&#160;</span></a>"
    ).format(
        path=path, bg=_GROUND, mark=_SIGNAL, fg=_TEXT_BRIGHT,
        mono=_MONO, sz=sz, note=note,
    )


_NODE_LINK_RE = re.compile(r'<a href="node:([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
_NODE_MARK_RE = re.compile(r'<span style="color:[^"]*;">&#9642;</span> ')


def drop_dead_links(rendered, leads_somewhere):
    """``rendered`` with a link only on the paths a click can show; the others keep their words.

    A prim's path looks like a node's (/lights/sky), and only the scene can tell them apart.
    ``leads_somewhere(path)`` asks it, so this belongs on the main thread, not in the formatter."""
    def keep(match):
        if leads_somewhere(html.unescape(match.group(1))):
            return match.group(0)
        words = _NODE_MARK_RE.sub("", match.group(2)).replace("&#160;</span>", "</span>")
        return re.sub(r'(<span style=")background:[^;"]*; ?', r"\1", words)
    return _NODE_LINK_RE.sub(keep, rendered) if rendered and "node:" in rendered else rendered


def _format_list_items(text):
    """Wrap runs of consecutive list items in <ul>, IN PLACE.

    2026-07-27, found on a live 2,727-node explain of karma_user_guide.hip:
    sections rendered EMPTY and every bullet appeared as one block at the bottom
    of the message.

    The previous implementation harvested every list item in the whole message
    with findall(), deleted them all with sub(""), and appended a single <ul> at
    the end. The bullets survived; their POSITION and their GROUPING did not. A
    message with three bulleted sections became three empty headings followed by
    one undifferentiated list - which is worse than no formatting, because the
    structure the answer was carrying is exactly what got destroyed.

    Now: walk line by line, and close a <ul> the moment the run of list items
    ends. A bullet renders between the heading it follows and the heading that
    follows it, which is the only property that matters here.
    """
    lines = text.split("\n")
    out = []
    run = []

    def _flush():
        if not run:
            return
        out.append('<ul style="margin:4px 0; padding-left:20px;">'
                   + "".join("<li>{}</li>".format(i) for i in run)
                   + "</ul>")
        run.clear()

    for line in lines:
        m = _LIST_ITEM_RE.match(line.strip())
        if m:
            # group(1) when the pattern captures the item body, else the line
            run.append(m.group(1) if m.groups() else line.strip())
        else:
            _flush()
            out.append(line)
    _flush()
    return "\n".join(out)


def _inline_markdown(text, font_scale):
    """Render text once; never run substitutions through generated HTML/code."""
    atom = re.compile(r"(`[^`\n]+`|\[[^\]\n]+\]\([^\s)]+\)|" + _NODE_PATH_RE.pattern + r")")

    def prose(value):
        value = html.escape(value)
        value = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", value)
        # One word between double underscores is a name, as __tmp__ or __init__, and is shown as typed.
        value = re.sub(r"(?<!\w)__([^_\n]*\s[^_\n]*)__(?!\w)", r"<strong>\1</strong>", value)
        value = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", value)
        # Any ** still standing here is UNPAIRED within this segment, and the usual
        # reason is that whatever it wrapped became an atom: "**/stage/lookdev**"
        # splits into "**", the node-path chip, "**", so neither half ever meets its
        # partner and the artist reads literal asterisks. Seen in the live panel
        # 2026-09-21 on "**/STAGE/LOOKDEV**" and "**GEOMETRY**".
        # Joe asked to un-bold the transcript, so the stranded markers are REMOVED
        # rather than promoted to <strong>: the chip's own colour is the emphasis.
        value = value.replace("**", "")
        return value

    out, pos = [], 0
    for match in atom.finditer(text):
        out.append(prose(text[pos:match.start()]))
        value = match.group(0)
        if value.startswith("`"):
            out.append(_format_inline_code(_INLINE_CODE_RE.fullmatch(value), font_scale))
        elif value.startswith("["):
            label, url = re.fullmatch(r"\[([^\]]+)\]\(([^)]+)\)", value).groups()
            try:
                parsed = urlsplit(url)
                safe = parsed.scheme in ("https", "http") and parsed.hostname and not parsed.username
            except ValueError:
                safe = False
            out.append('<a href="%s">%s</a>' % (html.escape(url, quote=True), html.escape(label))
                       if safe else html.escape(value))
        else:
            runs = _JOINED_RE.split(value)
            for i, run in enumerate(runs):
                last = i == len(runs) - 1
                path, rest = _split_node_path(run, text[match.end():] if last else "")
                if path:
                    out.append(_format_node_path(path, font_scale))
                out.append(prose(rest if last else rest + "-"))
        pos = match.end()
    out.append(prose(text[pos:]))
    return "".join(out)


def _markdown_blocks(raw, font_scale):
    out, paragraph, items = [], [], []
    list_kind = None

    def flush_paragraph():
        if paragraph:
            out.append('<p style="margin:6px 0;">' + "<br>".join(paragraph) + "</p>")
            paragraph.clear()

    def flush_list():
        if items:
            if list_kind == "ol":
                # A native list inside a padded frame keeps selection, copying
                # and node links. ChatDisplay rounds this frame after Qt paints
                # it; QTextDocument does not implement CSS border-radius.
                rows = "".join(
                    '<li style="color:{accent}; margin:{gap}px 0;">'
                    '<span style="color:{ink};">{item}</span></li>'.format(
                        accent=_t.CHAT_ASSISTANT, ink=_TEXT, item=item,
                        gap=max(8, round(12 * font_scale)))
                    for item in items)
                out.append(
                    '<table border="0" cellspacing="0" cellpadding="{pad}" '
                    'width="100%" bgcolor="{bg}" style="margin:12px 0;"><tr><td>'
                    '<ol style="margin:0;">{rows}</ol></td></tr></table>'.format(
                        pad=max(8, round(12 * font_scale)), bg=_t.RAISED, rows=rows))
            else:
                out.append('<ul style="margin:4px 0;">' +
                           "".join("<li>%s</li>" % item for item in items) + '</ul>')
            items.clear()

    for line in raw.splitlines():
        heading = re.match(r"^(#{1,6})\s+(.+)$", line)
        item = re.match(r"^\s*(?:([-+*])|\d+[.)])\s+(.+)$", line)
        if item:
            flush_paragraph()
            kind = "ul" if item.group(1) else "ol"
            if kind != list_kind:
                flush_list()
                list_kind = kind
            items.append(_inline_markdown(item.group(2), font_scale))
        else:
            flush_list()
            if heading:
                flush_paragraph()
                n = len(heading.group(1))
                # PNL-L1 (2026-09-21): heading sizes come from the type scale,
                # not from ``_BODY_PX + max(0, 4 - n)`` (15/14/13, two of which
                # were sizes no token owns). h1 = title bold, h2 = body bold,
                # h3 = body medium; deeper headings sit on h3.
                hsz, hwt = _HEADING_TYPE.get(n, _HEADING_TYPE[3])
                out.append(('<h{n} style="font-size:{sz}px; font-weight:{wt}; '
                            'margin:10px 0 4px;">{text}</h{n}>').format(
                    n=n, sz=_scale(hsz, font_scale), wt=hwt,
                    text=_inline_markdown(heading.group(2), font_scale)))
            elif not line.strip():
                flush_paragraph()
            else:
                paragraph.append(_inline_markdown(line, font_scale))
    flush_list()
    flush_paragraph()
    return "".join(out)


def _process_rich_text(raw, font_scale=1.0, signed=None):
    """Apply code block, inline code, node-chip, and list formatting. Returns
    ``(html, signed_used)``.

    2026-07-27, found on a live 2,727-node explain of karma_user_guide.hip:
    the v9 design attached the authorship suffix to the FIRST node chip in a
    message. That chip is wherever the first node path happens to fall - and on
    a structured answer it fell INSIDE A MARKDOWN TABLE CELL, rendering as
    ``/stage/lights - signed GLM 5.2`` mid-table. It reads as a text bug rather
    than a credit.

    Two docstrings described this feature differently: chat_display.py said
    "shown once at the head of a SYNAPSE group", this module said "the FIRST
    node chip carries the suffix". The implementation followed the second. The
    first is the better behaviour and the standalone note that renders it
    already existed as the fallback.

    So: chips never take the signature now, `signed_used` is always False, and
    the caller's standalone note always renders. Credit belongs to the message,
    not to whichever path was mentioned first.
    """
    if isinstance(raw, TrustedHtml):
        return str(raw), False
    parts = re.split(r"(```[^\n]*\n.*?```)", str(raw), flags=re.DOTALL)
    for i, part in enumerate(parts):
        if i % 2:
            match = re.fullmatch(r"```([^\n]*)\n(.*?)```", part, flags=re.DOTALL)
            parts[i] = _format_code_block(match, font_scale)
        else:
            parts[i] = _markdown_blocks(part, font_scale)
    return "".join(parts), False


def _format_response_ex(response, font_scale=1.0, signed=None):
    """format_response + ``signed_used`` (did a node chip carry the authorship
    suffix?). Internal — the public surface stays unchanged."""
    if isinstance(response, str):
        raw = response
        status = None
    else:
        raw = (
            response.get("message")
            or response.get("result")
            or response.get("content")
            or response.get("text")
            or str(response)
        )
        status = response.get("status")

    raw, signed_used = _process_rich_text(raw, font_scale, signed=signed)
    prefix = _status_prefix(status) if status else ""

    return (
        '<div style="color:{fg}; font-size:{sz}px;">{prefix}{body}</div>'
    ).format(
        fg=_TEXT, sz=_scale(_BODY_PX, font_scale), prefix=prefix, body=raw,
    ), signed_used


def format_response(response, font_scale=1.0):
    """Convert a SYNAPSE response (dict or str) to styled HTML.

    The agent voice: neutral body copy, no chrome. Node refs become artifact
    chips; a status, if present, leads with a single colored dot.
    """
    return _format_response_ex(response, font_scale)[0]


def _speaker_label(who, timestamp, font_scale):
    """A role label and quiet time; the native display supplies the ring image."""
    sz = _scale(_SMALL_PX, font_scale)
    # CRIT.md 2026-09-15 #1 (P2 · type scale): the timestamp rides the ramp.
    # max(sz - 1, 8) shipped it at 10px — a size the 11 / 12 / 15 / 19 ramp
    # does not have. Same size as the speaker label, one step of colour apart.
    ts = ('<span style="color:{d}; font-family:{mono}; font-size:{s}px;">&#160;&#160;{t}</span>'
          .format(d=_TEXT_DIM, mono=_MONO,
                  s=sz, t=html.escape(timestamp))
          if timestamp else "")
    colour = _speaker_colour(who)
    diameter = max(6, round(8 * font_scale))
    dot = ('<img src="synapse:assistant-ring" width="{s}" height="{s}" />&#160;&#160;'
           .format(s=diameter) if str(who).upper().startswith("SYNAPSE") else "")
    # PNL-L5 (R3-D): no family and no inline tracking here. The label's
    # typography has ONE owner — the tracked sans/500/caps font ChatDisplay
    # merges onto this block (_apply_turn_rhythm). Declaring mono + 1.2px
    # inline meant two owners disagreeing: the display's font won on the
    # widget, the inline pair won anywhere else the HTML was rendered.
    # Colour and size stay here (J3: the formatter is the colour owner).
    return ('<div style="font-size:{s}px; '
            'color:{c}; margin-bottom:3px;">{dot}{who}{ts}</div>').format(
        s=sz, c=colour, dot=dot, who=html.escape(who), ts=ts)


def _speaker_colour(who):
    """The one place a speaker's colour is decided (J3)."""
    return _SPEAKER["SYNAPSE" if str(who).upper().startswith("SYNAPSE") else "YOU"]


def _ruled_turn(body, rule, fg, body_sz, my):
    """A stable reading column with an optional two-pixel leading rule.

    Qt reliably paints table cells but not CSS border-left on blocks. User
    turns color the rule; assistant turns keep it transparent for open prose.
    """
    return (
        '<table border="0" cellspacing="0" cellpadding="0" width="100%" '
        'style="margin:{my}px 0;"><tr>'
        '<td width="2" style="background:{rule};"></td>'
        '<td width="14"></td>'
        '<td style="color:{fg}; font-size:{sz}px; line-height:150%;">{body}</td>'
        "</tr></table>"
    ).format(my=my, rule=rule, fg=fg, sz=body_sz, body=body)


def format_user_message(text, grouped=False, timestamp=None, font_scale=1.0):
    """The human voice: a sea-green hairline, neutral text, and a speaker
    label at the head of a group (``_ruled_turn`` carries the anatomy)."""
    escaped = html.escape(text).replace("\n", "<br>")
    body_sz = _scale(_BODY_PX, font_scale)
    my = _MSG_MARGIN_Y if grouped else _GROUP_MARGIN_Y
    label = "" if grouped else _speaker_label("YOU", timestamp, font_scale)
    return _ruled_turn(label + escaped, _SPEAKER["YOU"], _TEXT, body_sz, my)


def format_synapse_message(content, grouped=False, timestamp=None, font_scale=1.0,
                           signed=None):
    """Open body copy, a coral identity label, and real result/artifact content.

    The optional model signature appears once per assistant group, on its first
    artifact chip when present or as a quiet note otherwise. It is display only.
    """
    body, chip_signed = _format_response_ex(
        content, font_scale, signed=None if grouped else signed)
    my = _MSG_MARGIN_Y if grouped else _GROUP_MARGIN_Y
    label = "" if grouped else _speaker_label("SYNAPSE", timestamp, font_scale)
    note = ""
    if signed and not grouped and not chip_signed:
        note = (
            # PNL-L5: inline tracking left the file with the speaker row's.
            # This note is quiet body-voice chrome; it never needed a second
            # tracking owner of its own.
            '<div style="color:{dim}; font-size:{sz}px; '
            'margin-top:2px;">signed {who}</div>'
        ).format(dim=_TEXT_DIM, sz=_scale(_SMALL_PX, font_scale),
                 who=html.escape(str(signed)))
    return _ruled_turn(label + body + note, "transparent", _TEXT,
                       _scale(_BODY_PX, font_scale), my)


def format_system_message(text, font_scale=1.0):
    """A quiet, centered status interjection (not a speaker)."""
    escaped = html.escape(text)
    return (
        '<div style="text-align:center; color:{dim}; font-size:{sz}px; '
        'margin:6px 0; font-style:italic;">{text}</div>'
    ).format(dim=_TEXT_DIM, sz=_scale(_SMALL_PX, font_scale), text=escaped)


def format_timestamp_divider(timestamp_text, font_scale=1.0):
    """Group breaks are carried by negative space now, not timestamp chrome.
    Returns empty — kept so ChatDisplay's grouping call site is unchanged."""
    return ""


def format_typing_indicator(phase, font_scale, margin_y):
    """The 'SYNAPSE is thinking...' row ChatDisplay animates; ``phase`` 0-2
    picks one to three dots. Lives here, Qt-free, so the DES-D01 escape is
    checked on stock CPython (tests/test_code_font_attr_escape.py).

    J3: the SYNAPSE name and its dots take CONIFEROUS - one colour per
    speaker everywhere, the same one its label and rule carry."""
    return (
        '<div style="margin:{my}px 0; padding:{py}px {px}px;">'
        # PNL-L5 (R3-D): the indicator's SYNAPSE speaks in the speaker
        # row's voice — sans, no inline tracking. Tracking has one owner
        # now (the tracked font in _apply_turn_rhythm); an inline 1px on
        # top of it double-tracked the word.
        '<span style="color:{who}; font-family:{sans}; '
        'font-size:{sz}px; font-weight:{weight};">'
        'SYNAPSE</span> '
        '<span style="color:{dim}; font-style:italic; '
        'font-size:{sz}px;">is thinking'
        '<span style="color:{who};">{dots}</span>'
        '</span></div>'
    ).format(
        who=_t.CONIFEROUS,
        dim=_t.TEXT_SECONDARY,
        sz=int(_t.SIZE_SMALL * font_scale),
        dots="." * (phase + 1),
        my=margin_y,
        py=_t.SPACE_12 // 2, px=_t.SPACE_SM + _t.SPACE_XS // 2,
        # Escaped: the stack quotes its names and sits inside style="..."
        # (DES-D01) -- raw, it ended the attribute at 'font-family:'.
        sans=html.escape(_t.FONT_SANS_CSS, quote=True),
        weight=_t.WEIGHT_MEDIUM,
    )
