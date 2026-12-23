"""The single QSS generator — one stylesheet from the one token table.

Applied once at the panel root; cascades to every component by objectName +
dynamic property. This replaces the 314 inline-style occurrences and the 30
one-off get_*_stylesheet() helpers the audit found. Widget code carries NO raw
hex — it sets objectName/properties and lets this sheet style it.
"""

from . import tokens as t


def stylesheet(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    """Return the full panel stylesheet at the given user font-scale."""
    s = lambda px: t.scaled(px, scale)  # noqa: E731

    return f"""
/* ---- root + opaque sections ---------------------------------- */
/* NO global `QWidget {{ background: transparent }}` — that rule was the
   repaint-ghosting cause (transparent widgets never erase their backing store,
   so Houdini composites stale pixels). Every container is opaque instead.
   No font-family: inherit Houdini's app-level UI font (native). */
/* The root is FLAT. It used to carry a gradient field of PANEL +/-
   ATMOSPHERE_DELTA -- 8 levels out of 255 spread over 760px, which is a
   sub-perceptual ramp: roughly one level per 95 pixels. The argument for it was
   that a tall pane should not read as dead vinyl, but an effect that cannot be
   seen cannot do that job either, and it still cost a gradient on the widget
   that repaints most. Removing it is the one subtraction BOTH rendered
   directions agreed on (CRIT.md 2026-09-15), so it carries no design ruling.
   atmosphere() stays in tokens.py -- it is a sound utility with no consumer
   today, and deleting a function to prove a point is not a cleanup. */
QWidget#DsRoot {{
    background: {t.PANEL};
    color: {t.TEXT_PRIMARY};
    font-size: {s(t.SIZE_BODY)}px;
}}
QWidget#DsSection {{ background: {t.PANEL}; }}
QTextBrowser {{ background: {t.GROUND}; border: none; }}
QTextBrowser#DsChatTranscript {{ background: {t.PANEL}; }}
/* v9 rail: flat PANEL with a 1px HAIR bottom rule (the comp retired the
   cool→warm gradient wash). */
QWidget#DsHeader {{
    background: {t.PANEL};
    border-bottom: 1px solid {t.BORDER_STRONG};
    margin: 0 {t.GUTTER}px;
}}
QToolTip {{
    background: {t.SURFACE}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; padding: {t.SPACE_XS}px {t.SPACE_SM}px;
    border-radius: {t.RADIUS_SM}px; font-size: {s(t.SIZE_SMALL)}px;
}}

/* ---- buttons (variant via dynamic property) ------------------ */
QPushButton#DsButton {{
    border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_SM}px {t.SPACE_MD}px;
    font-size: {s(t.SIZE_UI)}px;
    font-weight: {t.WEIGHT_SEMIBOLD};
    border: 1px solid transparent;
}}
QPushButton#DsButton[variant="primary"] {{
    background: {t.SIGNAL_DEEP}; color: {t.TEXT_ON_ACCENT};
}}
QPushButton#DsButton[variant="primary"]:hover  {{ background: {t.SIGNAL}; }}
QPushButton#DsButton[variant="primary"]:pressed {{ background: {t.SIGNAL_PRESS}; }}
QPushButton#DsButton[variant="secondary"] {{
    background: {t.SURFACE}; color: {t.TEXT_PRIMARY}; border: 1px solid {t.BORDER_STRONG};
}}
QPushButton#DsButton[variant="secondary"]:hover  {{ background: {t.RAISED}; border-color: {t.TEXT_TERTIARY}; }}
QPushButton#DsButton[variant="secondary"]:pressed {{ background: {t.PRESS_BG}; }}
QPushButton#DsButton[variant="ghost"] {{
    background: transparent; color: {t.TEXT_SECONDARY}; border: 1px solid transparent;
}}
QPushButton#DsButton[variant="ghost"]:hover  {{ background: {t.HOVER_BG}; color: {t.TEXT_PRIMARY}; }}
QPushButton#DsButton[variant="danger"] {{
    background: transparent; color: {t.ERROR}; border: 1px solid {t.ERROR};
}}
QPushButton#DsButton[variant="danger"]:hover  {{ background: {t.STATE_TINTS["error"]}; }}
/* prominence (L5-16 amends L5-15): hero buttons keep the KNOCKOUT
   construction [variant="primary"] already uses -- accent fill,
   TEXT_ON_ACCENT ink -- but the fill is now SIGNAL_DEEP, the one deep
   blue SEND also takes (Joe's seat call: the coral read too loud on
   buttons; WARM keeps its non-button hero rules). Darkening the rest
   state is what frees the ramp: hover steps UP to SIGNAL (the old
   rest) and press steps DOWN to SIGNAL_PRESS, so the fill still
   responds to touch. TEXT_ON_ACCENT is the one sanctioned ink
   (5.60:1 on SIGNAL_DEEP -- AA). Quiet steps the type down the
   ladder. Placed before :disabled so the disabled state still
   wins and a hero button greys correctly. */
QPushButton#DsButton[prominence="hero"] {{
    background: {t.SIGNAL_DEEP}; color: {t.TEXT_ON_ACCENT}; border-color: transparent;
}}
QPushButton#DsButton[prominence="hero"]:hover   {{ background: {t.SIGNAL}; color: {t.TEXT_ON_ACCENT}; border-color: transparent; }}
QPushButton#DsButton[prominence="hero"]:pressed {{ background: {t.SIGNAL_PRESS}; border-color: transparent; }}
QPushButton#DsButton[prominence="quiet"] {{ color: {t.TEXT_TERTIARY}; }}
QPushButton#DsButton:disabled {{ background: {t.DISABLED_BG}; color: {t.TEXT_DISABLED}; border-color: transparent; }}

/* ---- STOP — the mark's second surface (L5-20, Joe's seat call) --
   MarkDot.set_halt_handler binds the loading mark to this button: one
   control, two surfaces. The mark's rule is "always in the one warm
   note (WARM)", so Stop takes the same coral as a knockout -- WARM
   fill, TEXT_ON_ACCENT ink (6.42:1 on WARM, past AA) -- instead of
   the danger red that made the two surfaces read unrelated. Hover and
   press ride the WARM companions; disabled matches its filled
   siblings (the button ships disabled + hidden until work is in
   flight). Metrics mirror #DsButton so only the paint changes. The
   danger variant itself is untouched: other widgets may rely on it.
   CRIT.md 2026-09-15 ranked change 5 moved the REST fill from HOT_SOFT to
   WARM, which is what this comment already claimed ("WARM fill") -- the code
   had drifted from its own note. Consequence, stated plainly: the :hover rule
   below is now the same WARM as rest, so hover feedback on Stop rides only
   :pressed (WARM_PRESS) until someone rules on WARM_HOVER. Out of scope here.
   Not profile-conditional -- Stop looks identical in all three. */
QPushButton#DsStop {{
    background: {t.WARM}; color: {t.TEXT_ON_ACCENT};
    border: none; border-radius: 12px; border-bottom-right-radius: 4px;
    padding: {t.SPACE_SM}px {t.SPACE_MD}px;
    font-size: {s(t.SIZE_UI)}px; font-weight: {t.WEIGHT_SEMIBOLD};
}}
QPushButton#DsStop:hover   {{ background: {t.WARM_HOVER}; }}
QPushButton#DsStop:pressed {{ background: {t.WARM_PRESS}; }}
QPushButton#DsStop:disabled {{ background: {t.DISABLED_BG}; color: {t.TEXT_DISABLED}; }}

/* ---- tabs: underline on a baseline track (v9 call 1) --------- */
/* Retires the filled-pill active state: tabs read as text on a shared 2px
   baseline; the active tab lights its rule + text (TEXT_BRIGHT per comp).
   Font family/size/tracking live on the QFont (LABEL role), never here.
   bc-wave BC-5: the #DsTabRow band is retired - the pills ride the context
   ribbon; profile choice is the overflow's menu. */
QPushButton#DsPill {{
    background: none; color: {t.TEXT_TERTIARY};
    border: none; border-bottom: 2px solid transparent; border-radius: 0;
    padding: 0 0 {t.SPACE_12}px 0;
}}
QPushButton#DsPill:hover  {{ color: {t.TEXT_BRIGHT}; }}
QPushButton#DsPill:disabled {{ color: {t.TEXT_DISABLED}; }}
QPushButton#DsPill[active="true"] {{
    color: {t.TEXT_BRIGHT}; border-bottom: 2px solid {t.SIGNAL};
}}

/* Model identity matches the coral ring; state is conveyed by the status line. */
QPushButton#DsAuthor {{
    background: transparent; border: 1px solid transparent;
    border-radius: {t.RADIUS_LG}px; border-bottom-right-radius: {t.RADIUS_SM}px;
    /* bc-wave BC-2 (Addendum 2): the token is a click target, not a glyph -
       SPACE_LG content + SPACE_XS air clears the 26px floor G3 measures. */
    min-height: {t.SPACE_LG}px; padding: {t.SPACE_XS}px {t.SPACE_XS}px;
    color: {t.MODEL_ACCENT};
}}
QPushButton#DsAuthor:hover {{
    color: {t.MODEL_ACCENT}; background: {t.RAISED};
}}
QPushButton#DsAuthor:focus {{ border-color: {t.CONTROL_OUTLINE}; }}

/* ---- rail token meter (tokens only, never $) + ⌘K chip -------- */
QLabel#DsMeter {{ color: {t.TEXT_TERTIARY}; }}
QLabel#DsKHint {{
    color: {t.TEXT_TERTIARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: 3px 7px;
}}
/* prominence (L5-14 amends L5-13): hero takes the accent its role calls
   for -- the token meter is economic, so SIGNAL; the ⌘K chip is an
   action affordance, so WARM. Quiet takes TEXT_TERTIARY -- the rung every
   other quiet rule in this sheet already names; the hint's box quiets to
   the HAIR rule.
   D3b (2026-09-15): these two used to name TEXT_DISABLED, reading it as a
   rung below tertiary. They are ACTIVE labels, so the SC 1.4.3 inactive
   exemption that lets TEXT_DISABLED sit under the AA floor does not cover
   them; borrowing the inactive ink was borrowing its exemption too. The
   paint does not move -- since D3 both roles resolved to the same grey --
   only the token they name, and the AA they now hold honestly. */
QLabel#DsMeter[prominence="hero"]  {{ color: {t.SIGNAL}; }}
QLabel#DsMeter[prominence="quiet"] {{ color: {t.TEXT_TERTIARY}; }}
QLabel#DsKHint[prominence="hero"]  {{ color: {t.WARM}; }}
QLabel#DsKHint[prominence="quiet"] {{ color: {t.TEXT_TERTIARY}; border-color: {t.HAIR}; }}

/* ---- type-set verbs (Direct act bar + Review actions) — Mile 7 --- */
/* Verbs read as type, not buttons: flat, mono, the chrome recedes. */
QPushButton#DsVerb {{
    background: transparent; border: none; padding: 2px 0;
    color: {t.TEXT_SECONDARY};
    font-size: {s(t.SIZE_SMALL)}px;
}}
QPushButton#DsVerb:hover {{ color: {t.TEXT_ACCENT}; }}
QPushButton#DsVerb[tone="ok"]     {{ color: {t.CONIFEROUS}; }}
/* tone="hot" carries NO hue (CRIT.md 2026-09-15 ranked change 5): a hot verb
   steps UP the grey ladder to TEXT_PRIMARY at the verb's own weight, while the
   rest of the row sits at TEXT_SECONDARY. Emphasis by value, not by a second
   action family. No font-weight row here on purpose -- a QSS font-weight on
   mono would request a DemiBold the bundled mono face does not ship (tokens.WEIGHT_BOLD
   note); weight belongs on QFont, where fontload maps >=600 to setBold. */
QPushButton#DsVerb[tone="hot"]    {{ color: {t.TEXT_PRIMARY}; }}
QPushButton#DsVerb[tone="accent"] {{ color: {t.TEXT_ACCENT}; }}
/* prominence (L5-14 amends L5-13): verbs are actions, so hero takes
   WARM, the human accent; after the tone rows so hero outranks a tone
   at rest. The :hover companion rides WARM_HOVER so hover feedback
   stays alive on hero verbs. */
QPushButton#DsVerb[prominence="hero"]  {{ color: {t.WARM}; }}
QPushButton#DsVerb[prominence="hero"]:hover {{ color: {t.WARM_HOVER}; }}
QPushButton#DsVerb[prominence="quiet"] {{ color: {t.TEXT_TERTIARY}; }}
/* PNL-L7 (ruling R2-B1): the Doctor verb's two HOUDINI_TAB_YELLOW rows are
   gone. Doctor is an action, so it takes the shipped action family with every
   other verb -- TEXT_SECONDARY at rest, TEXT_ACCENT (SIGNAL) on hover, from the
   base #DsVerb rules above. No new tint was added and no existing accent tint
   was unified (the cyan/blue three-source token trap stays untouched); the
   yellow simply left the action family, which is what "one family, SIGNAL,
   any count" already said. HOUDINI_TAB_YELLOW itself stays defined in tokens
   -- it is the Houdini tab chrome sample, not a status colour, and no status
   yellow anywhere else is touched by this leg. */

/* Quiet inset controls: geometry owns the complete outer height. */
QWidget#DsInsetFooter, QScrollArea#DsInsetFooterScroll {{ background: {t.PANEL}; border: none; }}
QPushButton#DsFooterLink, QLabel#DsFooterStatus {{
    background: {t.GROUND}; border: 1px solid {t.BORDER};
    border-radius: {s(t.RADIUS_CARD)}px; padding: 0 {s(t.SPACE_SM)}px;
    min-height: 0px;
    color: {t.TEXT_SECONDARY}; font-size: {s(t.SIZE_SMALL)}px;
    font-weight: {t.WEIGHT_REGULAR}; text-align: center;
}}
QPushButton#DsFooterLink:hover {{ background: {t.HOVER_BG}; color: {t.TEXT_PRIMARY}; }}
QPushButton#DsFooterLink:pressed {{ background: {t.FIELD_INSET}; }}
QPushButton#DsFooterLink:focus {{ background: {t.HOVER_BG}; border: 1px solid {t.CONTROL_OUTLINE}; color: {t.TEXT_PRIMARY}; }}
QPushButton#DsFooterLink:disabled {{ color: {t.TEXT_DISABLED}; }}

/* ---- two-axis palette chips (⌘K · DO × WHERE) ---------------- */
/* Cells, not boxes: the chip is no longer a rounded rectangle floating in the
   row. Selection is carried by a left edge-marker plus a flat wash that runs
   to the type -- an irregular cell boundary (marked on one side, open on the
   others) instead of a uniform pill. Radius drops to 0 so nothing reads as a
   button; the asymmetric padding keeps the type optically centred. */
QPushButton#DsChip {{
    background: transparent; color: {t.MUSHROOM};
    border: none; border-left: {t.STROKE_PX:.0f}px solid transparent;
    border-radius: 0px; padding: 3px 8px 3px 7px;
    font-size: {s(t.SIZE_SMALL)}px;
}}
QPushButton#DsChip:hover {{ color: {t.TEXT_SECONDARY}; }}
QPushButton#DsChip[active="true"] {{
    background: {t.SIGNAL_TINT}; color: {t.TEXT_ACCENT};
    border-left: {t.STROKE_PX:.0f}px solid {t.SIGNAL};
}}

/* ---- command-palette list ------------------------------------ */
QListWidget#DsList {{
    background: transparent; color: {t.TEXT_PRIMARY};
    border: none; outline: none;
}}
/* bc-wave BC-3: ONE row rule for both palettes. min-height is content-box
   (probed, Qt 6.8.3), so SPACE_LG content + 2 x SPACE_SM padding renders a
   SPACE_XL (40) row - the card-band dimension; the gap between rows is the
   `stack` role's view spacing (rhythm.apply), paid on both sides. */
QListWidget#DsList::item, QListWidget#DsCommandResults::item {{
    min-height: {t.SPACE_LG}px; padding: {t.SPACE_SM}px {t.SPACE_MD}px;
    border-radius: {t.RADIUS_SM}px;
}}
QListWidget#DsList::item:selected {{ background: {t.SIGNAL_TINT}; color: {t.TEXT_ACCENT}; }}

/* ---- cards & drawers ----------------------------------------- */
QWidget#DsCard {{
    background: {t.SURFACE}; border: 1px solid {t.BORDER};
    border-radius: {t.RADIUS_LG}px;
}}
/* No QWidget#DsCard[tone=...] rows: DEAD, deleted per CRIT.md 2026-09-15
   ranked change 6 (P8). Verified before deleting -- the only three c.Card
   subclasses are gate_widget._ProposalCard:169, lookdev_suggestion
   .LookdevSuggestionCard:92 and recall_card.RecallCard:107; none passes a
   `tone` to Card.__init__ (components.py:84-85) and components.set_tone:87 has
   zero callers repo-wide. gate_widget.py:142 sets tone on VERBS, and its own
   docstring :172 says "A DsCard (no tone - the level is never a border hue)".
   These rows never painted. */

/* ---- badges / chips ------------------------------------------ */
QLabel#DsBadge {{
    border-radius: {t.RADIUS_SM}px; padding: 1px {t.SPACE_SM}px;
    font-size: {s(t.SIZE_SMALL)}px; font-weight: {t.WEIGHT_SEMIBOLD};
    background: {t.RAISED}; color: {t.TEXT_SECONDARY};
}}
QLabel#DsBadge[kind="grow"]  {{ color: {t.GROW};  background: {t.STATE_TINTS["grow"]}; }}
QLabel#DsBadge[kind="warn"]  {{ color: {t.WARN};  background: {t.STATE_TINTS["warn"]}; }}
QLabel#DsBadge[kind="error"] {{ color: {t.ERROR}; background: {t.STATE_TINTS["error"]}; }}
QLabel#DsBadge[kind="signal"]{{ color: {t.SIGNAL};background: {t.STATE_TINTS["signal"]}; }}
/* prominence (L5-14 amends L5-13): badges report technical status, so
   hero takes SIGNAL; type only -- kind backgrounds keep. */
QLabel#DsBadge[prominence="hero"]  {{ color: {t.SIGNAL}; }}
QLabel#DsBadge[prominence="quiet"] {{ color: {t.TEXT_TERTIARY}; }}

/* ---- text inputs (v9 call 2: darker field-inset grey) -------- */
QTextEdit#DsInput, QLineEdit#DsField {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_MD}px 15px; font-size: {s(t.SIZE_UI)}px;
    selection-background-color: {t.SIGNAL_TINT_STRONG};
}}
QTextEdit#DsInput:focus, QLineEdit#DsField:focus {{ border-color: {t.CONTROL_OUTLINE}; }}
QTextEdit#DsInput[softEditorial="true"] {{
    border: 3px solid {t.BORDER};
    border-top-left-radius: 20px; border-top-right-radius: 20px;
    border-bottom-left-radius: 20px; border-bottom-right-radius: 6px;
}}
QTextEdit#DsInput[softEditorial="true"]:focus {{ border-color: {t.CONTROL_OUTLINE}; }}

/* ---- SEND — embedded bottom-right inside the composer (comp) --- */
/* Coral actions share the assistant identity. */
QPushButton#DsSend {{
    background: {t.WARM}; color: {t.TEXT_ON_ACCENT};
    border: 1px solid {t.WARM}; border-radius: {t.scaled(9, scale)}px;
    padding: {t.scaled(7, scale)}px 14px;
}}
QPushButton#DsSend:hover   {{ background: {t.WARM_HOVER}; }}
QPushButton#DsSend:pressed {{ background: {t.WARM_PRESS}; }}
QPushButton#DsSend:focus {{ border-color: {t.TEXT_PRIMARY}; }}
QPushButton#DsSend:disabled {{ background: {t.DISABLED_BG}; color: {t.TEXT_DISABLED}; border-color: {t.DISABLED_BG}; }}

/* ---- role labels (color; font set in Python from TYPE_ROLES) -- */
QLabel[role="title"]   {{ color: {t.TEXT_BRIGHT}; }}
QLabel[role="body"]    {{ color: {t.TEXT_PRIMARY}; }}
QLabel[role="caption"] {{ color: {t.TEXT_TERTIARY}; }}
QLabel[role="label"]   {{ color: {t.TEXT_SECONDARY}; }}
QLabel[role="accent"]  {{ color: {t.TEXT_ACCENT}; }}

/* ---- prominence (set by the profile compositor) -- L5-13/L5-14 -- */
/* Hero TAKES THE ACCENT (L5-14): each ID-qualified rule above lifts its
   widget to the accent its own role already calls for -- WARM for
   human/orientation widgets, SIGNAL for technical/economic ones, per
   the roles tokens.py records for the two accents. SIGNAL + WARM are
   the two-accent ceiling: never a third.

   ACTIONS: ONE FAMILY, SIGNAL, ANY COUNT. (CRIT.md 2026-09-15 ranked
   change 5, replacing this comment's own former clause "colour emphasis
   only, never size, font, or layout".) That clause was the policy that
   generated the drift: if hue IS the emphasis mechanism, then every new
   shade of emphasis has to arrive as a new hue, and the panel grew
   four of them on one verb class -- ok/hot/accent/doctor -- plus a
   fifth by prominence. The count is now unbounded but the family is
   not: an action is SIGNAL (tokens.SIGNAL / TEXT_ACCENT / SIGNAL_DEEP),
   however many actions a view holds, so SEND and APPROVE on the same
   screen read as one system rather than two. WARM is NOT an action
   hue: it is the ruled mark plus Stop. CONIFEROUS is ruled (J1/J3) as
   the verified/ok state mark. Emphasis inside the family is carried by
   VALUE on the grey ladder -- TEXT_PRIMARY up, TEXT_TERTIARY down (see
   tone="hot" above and quiet below) -- and by weight on QFont, never by
   a new hue. Quiet steps DOWN that ladder (toward TEXT_TERTIARY).
   Still never size or layout. Standard prominence has NO rule on purpose: expert
   == v5.42.0 exactly (L5-5), so unmarked widgets must render exactly
   as today. The bare selectors below are the roleless fallback: with
   no role to read they step to TEXT_BRIGHT -- an accent here would
   pick a side the stylesheet has no basis for. ID-qualified variants
   live beside their components above -- a bare attribute selector
   loses the QSS specificity contest against the `#Ds*` rules. */
*[prominence="hero"]  {{ color: {t.TEXT_BRIGHT}; }}
*[prominence="quiet"] {{ color: {t.TEXT_TERTIARY}; }}
QLabel[prominence="hero"]  {{ color: {t.TEXT_BRIGHT}; }}
QLabel[prominence="quiet"] {{ color: {t.TEXT_TERTIARY}; }}

/* PD-LEVER: inherited density-padding rules removed. Padding is fixed;
   only outer margins below and role layout gaps respond to density. */

/* ---- sec.7 five-camera-region rhythm (BP2-PANELDESIGN) -------- */
/* The spacing pass — docs/PANEL_RHYTHM_SPEC.md. Extends the density lever to
   the QSS-reachable camera-region widgets: each region's GROUP GAP breathes by
   the sec.7 multiplier (airy x1.5 / standard x1 / tight x0.75) while paddings
   stay fixed. Gaps ride `margin` — the one gap lever QSS owns; QLayout.setSpacing
   lives in Python (synapse_panel.py), outside this leg's designsystem-only
   territory, so the residual inter-item spacing is the GUI sign-off's to judge
   (gui_required). Standard has NO density-keyed rule: the base `margin` rules
   below ARE the x1 rhythm, so the sheet never emits a standard density block and
   expert stays a manifest match to v5.42.0 (the pin is manifest-only). Every
   stepped value is
   round(base x multiplier) via tokens.gap(); a density block carries margin
   ONLY — no colour, font, size, radius or border (test_rope_density). Regions 3
   (recall card, greenfield) and 4 (token-face rows, inline-styled, no
   objectNames) are not QSS-reachable this leg — see the spec's §5 ledger. */

/* Region 1 — profile tab strip: the row's group gap below its hairline rule. */

/* Region 2 — verb rail: the verb group's vertical breathing (the doubled
   inter-verb gap itself stays Python setSpacing(24), kept per sec.7). */
QPushButton#DsVerb {{ margin-top: {t.SPACE_SM}px; margin-bottom: {t.SPACE_SM}px; }}
#DsRoot[density="airy"] QPushButton#DsVerb {{ margin-top: {t.gap(t.SPACE_SM, "airy")}px; margin-bottom: {t.gap(t.SPACE_SM, "airy")}px; }}
#DsRoot[density="tight"] QPushButton#DsVerb {{ margin-top: {t.gap(t.SPACE_SM, "tight")}px; margin-bottom: {t.gap(t.SPACE_SM, "tight")}px; }}

/* Region 5 — .hip ribbon + header status: the header group gap below its rule.
   DEFERRED 2026-09-16, not kept on merit. These three rules are dead: Qt does
   not paint margin on a bare QWidget selector, so they draw nothing, and they
   perturb the rail's measured height with an inconsistent sign across densities
   (airy -8, standard 0, tight +4) -- a rule that shrinks airy and grows tight
   inverts the density lever. They should go.
   What stopped it: removing the bare rule requires listing QWidget#DsHeader in
   test_panel_sweep_a's BC_WAVE_RULED_SELECTORS, and that list strips a whole
   rule by selector from the append-only comparison. QWidget#DsHeader also names
   the LIVE background/hairline rule forty lines up, so the entry would stop
   guarding a rule that is still shipping. Trading a real guard on a live rule
   for the deletion of one that paints nothing is a bad trade. Nothing visible
   changes either way: expert is the only composable profile, so the airy and
   tight branches cannot fire for an artist today. Needs a by-declaration
   exemption, not a by-selector one. */
/* Standard pays no margin here: 8px put the hairline behind the header rows. */
#DsRoot[density="airy"] QWidget#DsHeader {{ margin-bottom: {t.gap(t.SPACE_SM, "airy")}px; }}
#DsRoot[density="tight"] QWidget#DsHeader {{ margin-bottom: {t.gap(t.SPACE_SM, "tight")}px; }}

/* ---- progress ------------------------------------------------ */
QProgressBar#DsProgress {{
    background: {t.SURFACE}; border: none; border-radius: {t.RADIUS_SM}px;
    height: {t.SPACE_XS}px; text-align: center;
}}
QProgressBar#DsProgress::chunk {{ background: {t.SIGNAL}; border-radius: {t.RADIUS_SM}px; }}

/* ---- cook bar (comp .cookbar): 3px neutral track, RAISED fill --- */
QProgressBar#DsCookBar {{
    background: {t.GROUND}; border: none; border-radius: 2px;
}}
QProgressBar#DsCookBar::chunk {{ background: {t.RAISED}; border-radius: 2px; }}

/* ---- Work-face acts row (comp .acts): quiet HAIR top rule ----- */
QWidget#DsActs {{
    background: {t.PANEL};
    border-top: 1px solid {t.HAIR};
}}

/* ---- scrollbars (quiet) -------------------------------------- */
QScrollBar:vertical {{ background: transparent; width: {t.SPACE_SM}px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t.RAISED}; border-radius: {t.RADIUS_SM}px; min-height: {t.SPACE_LG}px; }}
QScrollBar::handle:vertical:hover {{ background: {t.BORDER_STRONG}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ---- menus --------------------------------------------------- */
QMenu {{ background: {t.SURFACE}; color: {t.TEXT_PRIMARY}; border: 1px solid {t.BORDER}; padding: {t.SPACE_SM}px; }}
QMenu::item {{ padding: {t.SPACE_SM}px {t.SPACE_MD}px; border-radius: {t.RADIUS_SM}px; }}
QMenu::item:selected {{ background: {t.HOVER_BG}; color: {t.TEXT_ACCENT}; }}
""" + _rhythm_stylesheet(scale)


def _rhythm_stylesheet(scale):
    """Generic opt-in patterns. QFont owns mono/case/tracking in rhythm.py.

    Layout-bearing row/tag containers get padding from rhythm's fixed margins;
    leaf labels/buttons get QSS padding. Never apply both to one component.
    Label and tag type is BODY size: the type-floor gate (body is the floor)
    made the old 0.72x / 0.68x ratios unreachable, so they were a lie in the
    sheet (landing r3, RULING-4e). Contrast comes from case, tracking, colour.
    """
    s = lambda px: max(t.FONT_FLOOR_PX, t.scaled(px, scale))  # noqa: E731
    base = f"""
/* ---- PD generic rhythm patterns ------------------------------ */
#DsRoot [rhythm_role="label"] {{
    color: {t.TEXT_SECONDARY}; border: none;
    font-size: {s(t.SIZE_BODY)}px; font-weight: {t.WEIGHT_MEDIUM};
    padding: 0;
    margin-top: {t.SPACE_LG}px; margin-bottom: {t.SPACE_12}px;
}}
#DsRoot [rhythm_role="label"]#DsParmSection {{ margin-top: {t.SPACE_32}px; }}
#DsRoot [rhythm_role="row"] {{
    color: {t.TEXT_PRIMARY}; background: {t.PANEL};
    font-size: {s(t.SIZE_BODY)}px; font-weight: {t.WEIGHT_REGULAR};
    min-height: {t.ROW_MIN_H}px; border-radius: {t.RADIUS_MD}px;
    border: 1px solid {t.BORDER}; padding: 0;
}}
#DsRoot QLabel[rhythm_role="row"], #DsRoot QPushButton[rhythm_role="row"] {{
    padding: {t.SPACE_12}px {t.SPACE_MD}px;
}}
#DsRoot [rhythm_role="row"] > #DsRowGlyph {{
    min-width: {t.ROW_MIN_H - 1}px; max-width: {t.ROW_MIN_H - 1}px;
    min-height: {t.ROW_MIN_H}px; max-height: {t.ROW_MIN_H}px;
    border: none; border-right: 1px solid {t.BORDER}; padding: 0; margin: 0;
}}
#DsRoot [rhythm_role="tag"], #DsRoot QLabel#DsBadge[rhythm_role="tag"] {{
    color: {t.TEXT_SECONDARY}; background: {t.SURFACE};
    font-size: {s(t.SIZE_BODY)}px; font-weight: {t.WEIGHT_MEDIUM};
    border: none; border-radius: {t.RADIUS_ROUND}px; padding: 0;
    margin-left: {t.SPACE_MD}px;
}}
#DsRoot QLabel[rhythm_role="tag"], #DsRoot QPushButton[rhythm_role="tag"],
#DsRoot QLabel#DsBadge[rhythm_role="tag"] {{
    padding: {t.SPACE_12 // 2}px {t.SPACE_SM + t.SPACE_XS // 2}px;
}}
/* BLOCKED is the top of the grey ladder, not a hue (CRIT.md 2026-09-15 ranked
   change 5): TEXT_BRIGHT at the tag's own weight. */
#DsRoot [rhythm_role="tag"][status="BLOCKED"],
#DsRoot QLabel#DsBadge[rhythm_role="tag"][status="BLOCKED"] {{ color: {t.TEXT_BRIGHT}; }}

/* The collection role owns inter-card gaps. Individual cards keep their
   fixed-band interior separate from that collection layout. */
QWidget#DsCard {{
    border-radius: {t.RADIUS_CARD}px;
    font-size: {s(t.SIZE_BODY)}px; font-weight: {t.WEIGHT_REGULAR};
}}
#DsCard > #DsCardHeader {{
    min-height: {t.SPACE_XL - 1}px; max-height: {t.SPACE_XL - 1}px;
    padding: 0 {t.SPACE_MD}px; margin: 0;
    border: none; border-bottom: 1px solid {t.BORDER};
}}
#DsCard > #DsCardBody {{
    padding: {t.SPACE_MD}px; margin: 0;
    border: none; border-bottom: 1px solid {t.BORDER};
}}
QTextBrowser#DsCardBody[role="lookdev_suggestion"] {{
    color: {t.TEXT_PRIMARY}; font-size: {s(t.SIZE_BODY)}px;
}}
#DsCard > #DsCardFooter {{
    min-height: {t.SPACE_XL}px; max-height: {t.SPACE_XL}px;
    padding: 0 {t.SPACE_MD}px; margin: 0; border: none;
}}
#DsCard > #DsCardFooter[role="lookdev_suggestion"] {{
    min-height: {t.SPACE_XL * 2}px; max-height: {t.SPACE_XL * 2}px;
}}
#DsRoot [rhythm_role="parm_row"] {{
    font-size: {s(t.SIZE_BODY)}px; font-weight: {t.WEIGHT_REGULAR};
    min-height: {t.SPACE_LG}px; padding: 0; margin: 0;
}}
#DsRoot [rhythm_role="parm_row"] > #DsParmLabel {{
    min-width: {t.SPACE_32 * 4}px; max-width: {t.SPACE_32 * 4}px;
    color: {t.TEXT_SECONDARY}; padding: 0; margin: 0;
}}
#DsRoot [rhythm_role="parm_row"] > #DsParmValue {{
    min-width: {t.SPACE_32 * 2}px; max-width: {t.SPACE_32 * 2}px;
    color: {t.TEXT_PRIMARY}; padding: 0; margin: 0;
}}
#DsRoot [rhythm_role="parm_row"] > #DsParmControl {{ padding: 0; margin: 0; }}
"""
    # Only margins in these blocks; standard is the unconditional base above.
    for density in ("airy", "tight"):
        base += f"""
#DsRoot[density="{density}"] [rhythm_role="label"] {{
    margin-top: {t.gap(t.SPACE_LG, density)}px;
    margin-bottom: {t.gap(t.SPACE_12, density)}px;
}}
#DsRoot[density="{density}"] [rhythm_role="label"]#DsParmSection {{
    margin-top: {t.gap(t.SPACE_32, density)}px;
}}
#DsRoot[density="{density}"] [rhythm_role="tag"],
#DsRoot[density="{density}"] QLabel#DsBadge[rhythm_role="tag"] {{
    margin-left: {t.gap(t.SPACE_MD, density)}px;
}}
"""
    return base


# --- SWEEP_A (chat_panel.py)
# The existing generator above is immutable for this leg. Compose the sweep's
# scoped rules at this seam so downstream sweep blocks can compose in turn.
#
# Type (landing r3 repair, F-C1): no rule below names a family. Families ride
# the QFont - fontload.apply_family / tracked_font / rhythm._apply_type - and
# gate_widget.py (shipped) applies the mono family that way. The SWEEP_A
# widgets nothing ships (chat_panel, context_bar, quick_actions, hda_views)
# render in the QApplication font (Houdini's UI face) until they are wired
# into the shipped panel; at that seam they take the family by QFont too.
_sweep_a_base_stylesheet = stylesheet
_sweep_a_builders = []


def _sweep_a_section(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    return "\n".join(
        builder(scale) for builder in _sweep_a_builders)


def _sweep_a_rule(name, css, color=None, descendants=False):
    """Qualify migrated declarations so they cannot spill onto other regions."""
    import re

    target = '[sweep_a_style="%s"]' % name
    if color is not None:
        target += '[sweep_a_color="%s"]' % color
    if "{" not in css:
        css = "* {" + css + "}"
    rules = []
    for selectors, declarations in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        scoped = []
        for selector in selectors.split(","):
            selector = selector.strip()
            head, sep, pseudo = selector.partition(":")
            direct = head + target + (sep + pseudo if sep else "")
            scoped.extend((direct, "#DsRoot " + direct))
            if descendants:
                scoped.extend(("*" + target + " " + selector,
                               "#DsRoot " + "*" + target + " " + selector))
        rules.append(", ".join(scoped) + " {" + declarations + "}")
    return "\n".join(rules)


def _sweep_a_legacy_argb(color, suffix):
    """Preserve Qt's ARGB interpretation of the old token-plus-suffix colors.

    Qt parses eight hex digits as alpha/red/green/blue, not RGBA. Express that
    existing paint with integer rgba() channels through the token helper; do
    not silently correct the legacy channel order during a rhythm migration.
    """
    return t.rgba("#" + color[3:] + suffix, int(color[1:3], 16))


def sweep_a_style(widget, name, color=None):
    """State transitions select prebuilt QSS rules, then repolish this widget."""
    widget.setProperty("sweep_a_style", name)
    widget.setProperty("sweep_a_color", color)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def fit_header_line(header, inset):
    """The header's hairline is a border, so its inset is a style margin."""
    header.setStyleSheet(
        "QWidget#DsHeader {{ margin-left: {0}px; margin-right: {0}px; }}".format(inset))


def install_sweep_a_root(root):
    """The alternate chat entry has no compositor; install the same authority."""
    from . import rhythm

    root.setStyleSheet(stylesheet())
    rhythm.apply(root, root.property("density") or "standard")

# --- SWEEP_A (chat_panel.py)
def _sweep_a_chat_panel_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    s = lambda px: max(t.FONT_FLOOR_PX, t.scaled(px, scale))  # noqa: E731
    rules = []
    rules.append(_sweep_a_rule("chat_root", f"""
QWidget {{  background: {t.NEAR_BLACK};  color: {t.BONE}; }}
""", descendants=True))
    rules.append(_sweep_a_rule("chat_hda", f"""
QWidget#HdaModeWidget {{  background: {t.VOID};}}
QTextEdit#HdaPromptInput {{  background: {t.FIELD_INSET};  color: {t.BONE};  border: 1px solid {t.GRAPHITE};  border-radius: 4px;  padding: 12px; font-size: {s(t.SIZE_BODY)}px;  selection-background-color: {_sweep_a_legacy_argb(t.SIGNAL, "40")} ;}}
QTextEdit#HdaPromptInput:focus {{  border-color: {t.SIGNAL};}}
QComboBox#HdaContextSelector {{  background: {t.CARBON};  color: {t.SILVER};  border: 1px solid {t.GRAPHITE};  border-radius: 4px;  padding: 6px 12px; font-size: {s(t.SIZE_LABEL)}px;}}
QPushButton#HdaGenerateBtn {{  background: {t.SIGNAL};  color: {t.VOID};  border: none;  border-radius: 4px;  padding: 10px 24px; font-size: {s(t.SIZE_LABEL)}px;  font-weight: {t.WEIGHT_BOLD};}}
QPushButton#HdaGenerateBtn:hover {{  background: {_sweep_a_legacy_argb(t.SIGNAL, "CC")} ;}}
QPushButton#HdaGenerateBtn:pressed {{  background: {_sweep_a_legacy_argb(t.SIGNAL, "99")} ;}}
QWidget#BuildingView {{  background: {t.CARBON};}}
QLabel#StageLabel {{  font-size: {s(t.SIZE_LABEL)}px;}}
QProgressBar#HdaProgressBar {{  background: {t.GRAPHITE};  border: none;  border-radius: 3px;  height: 6px;}}
QProgressBar#HdaProgressBar::chunk {{  background: {t.FIRE};  border-radius: 3px;}}
QLabel#NodePathLabel {{  font-size: {s(t.SIZE_BODY)}px;  color: {t.GROW};  padding: 8px 12px;  background: {_sweep_a_legacy_argb(t.GROW, "10")} ;  border-radius: 4px;}}
QTableWidget#ParamTable {{  background: {t.CARBON};  color: {t.SILVER};  border: 1px solid {t.GRAPHITE};  gridline-color: {t.GRAPHITE}; font-size: {s(t.SIZE_LABEL)}px;}}
QTableWidget#ParamTable::item {{{{  padding: 4px 8px;}}}}
QHeaderView::section {{  background: {t.GRAPHITE};  color: {t.BONE};  font-weight: {t.WEIGHT_BOLD};  padding: 4px 8px;  border: none;}}
QPushButton#ModeToggleActive {{  background: {_sweep_a_legacy_argb(t.SIGNAL, "26")} ;  border: 1px solid {_sweep_a_legacy_argb(t.SIGNAL, "66")} ;  color: {t.SIGNAL};  border-radius: 4px;  padding: 4px 12px; font-size: {s(t.SIZE_LABEL)}px;  font-weight: {t.WEIGHT_BOLD};}}
QPushButton#ModeToggleInactive {{  background: transparent;  border: 1px solid {t.GRAPHITE};  color: {t.SLATE};  border-radius: 4px;  padding: 4px 12px; font-size: {s(t.SIZE_LABEL)}px;}}
QPushButton#ModeToggleInactive:hover {{  border-color: {t.SILVER};  color: {t.SILVER};}}
QPushButton#HdaActionBtn {{  background: {t.CARBON};  color: {t.SILVER};  border: 1px solid {t.GRAPHITE};  border-radius: 4px;  padding: 8px 16px; font-size: {s(t.SIZE_LABEL)}px;}}
QPushButton#HdaActionBtn:hover {{  border-color: {_sweep_a_legacy_argb(t.SIGNAL, "66")} ;  color: {t.BONE};}}
QPushButton#CancelBtn {{  background: transparent;  color: {t.SLATE};  border: 1px solid {t.GRAPHITE};  border-radius: 4px;  padding: 8px 16px; font-size: {s(t.SIZE_LABEL)}px;}}
QPushButton#CancelBtn:hover {{  color: {t.ERROR};  border-color: {_sweep_a_legacy_argb(t.ERROR, "66")} ;}}
""", descendants=True))
    rules.append(_sweep_a_rule("chat_input_container", f"""
background: transparent; border-top: 1px solid {t.GRAPHITE};
"""))
    rules.append(_sweep_a_rule("chat_input", f"""
QTextEdit {{  background: {t.VOID};  color: {t.BONE};  border: 1px solid {t.GRAPHITE};  border-radius: 6px;  padding: 8px 12px; font-size: {s(t.SIZE_UI)}px;}}
QTextEdit:focus {{  border: 1px solid {t.SIGNAL};}}
"""))
    rules.append(_sweep_a_rule("chat_send", f"""
QPushButton {{  background: {t.SIGNAL};  color: {t.VOID};  border: none;  border-radius: 6px;  padding: 8px 20px; font-size: {s(t.SIZE_UI)}px;  font-weight: {t.WEIGHT_BOLD};}}
QPushButton:hover {{  background: {t.SIGNAL_HOVER};}}
QPushButton:pressed {{  background: {t.SIGNAL_PRESS};}}
"""))
    for color in (t.SIGNAL, t.GROW, t.ERROR, t.WARN, t.FIRE, t.SLATE,
                  t.GRAPHITE, t.TEXT_SECONDARY, t.TEXT_TERTIARY, t.TEXT_BRIGHT):
        rules.append(_sweep_a_rule("chat_font", f"""
QPushButton{{border:none;background:transparent;padding:0;color:{color};}}
""", color=color))
    rules.append(_sweep_a_rule("chat_menu", f"""
QMenu {{  background: {t.CARBON}; color: {t.BONE}; border: 1px solid {t.GRAPHITE}; }}
QMenu::item:selected {{  background: {t.HOVER_BG}; }}
"""))
    rules.append(_sweep_a_rule("chat_connection", f"""
QWidget#connection_frame {{  background: {t.CARBON};  border-top: 1px solid {t.GRAPHITE};  min-height: 52px;  max-height: 52px;}}
"""))
    for color in (t.SIGNAL, t.GROW, t.ERROR, t.WARN, t.FIRE, t.SLATE,
                  t.GRAPHITE, t.TEXT_SECONDARY, t.TEXT_TERTIARY, t.TEXT_BRIGHT):
        rules.append(_sweep_a_rule("chat_dot", f"""
color: {color}; font-size: {s(t.GLYPH_MD)}px; border: none;
""", color=color))
    for color in (t.SIGNAL, t.GROW, t.ERROR, t.WARN, t.FIRE, t.SLATE,
                  t.GRAPHITE, t.TEXT_SECONDARY, t.TEXT_TERTIARY, t.TEXT_BRIGHT):
        rules.append(_sweep_a_rule("chat_status", f"""
color: {color};  font-size: {s(t.SIZE_SMALL)}px; border: none;
""", color=color))
    rules.append(_sweep_a_rule("chat_halt", f"""
QPushButton {{  background: transparent;  color: {t.FIRE};  border: 1px solid {t.FIRE};  border-radius: 3px;  padding: 4px 10px; font-size: {s(t.SIZE_LABEL)}px;  font-weight: {t.WEIGHT_BOLD};}}
QPushButton:hover {{  background: {_sweep_a_legacy_argb(t.FIRE, "20")} ;}}
QPushButton:pressed {{  background: {_sweep_a_legacy_argb(t.FIRE, "40")} ;}}
"""))
    rules.append(_sweep_a_rule("chat_connect", f"""
QPushButton#connect_button {{  background: transparent;  color: {t.SIGNAL};  border: 1px solid {t.SIGNAL};  border-radius: 3px; font-size: {s(t.SIZE_SMALL)}px;  padding: 4px 12px;  min-width: 100px;}}
QPushButton#connect_button:hover {{  background: rgba(143, 179, 217, 0.1);}}
QPushButton#connect_button:pressed {{  background: rgba(143, 179, 217, 0.2);}}
"""))
    rules.append(_sweep_a_rule("chat_url", f"""
QPushButton#ws_path_button {{  background: transparent;  color: {t.SLATE};  border: 1px solid {t.GRAPHITE};  border-radius: 3px; font-size: {s(t.SIZE_LABEL)}px;  padding: 4px 8px;}}
QPushButton#ws_path_button:hover {{  color: {t.SIGNAL};  border-color: {t.SIGNAL};  background: rgba(143, 179, 217, 0.1);}}
QPushButton#ws_path_button:pressed {{  background: rgba(143, 179, 217, 0.2);}}
"""))
    rules.append(_sweep_a_rule("chat_toolbar", f"""
background: {t.CARBON}; border-bottom: 1px solid {t.GRAPHITE};
"""))
    return "\n".join(rules)

_sweep_a_builders.append(_sweep_a_chat_panel_stylesheet)

# --- SWEEP_A (face_review.py)
def _sweep_a_face_review_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    s = lambda px: max(t.FONT_FLOOR_PX, t.scaled(px, scale))  # noqa: E731
    rules = []
    rules.append(_sweep_a_rule("review_verdict", f"""
color:{t.TEXT_BRIGHT};
"""))
    rules.append(_sweep_a_rule("review_meta", f"""
color:{t.TEXT_TERTIARY}; font-size: {s(t.SIZE_LABEL)}px;
"""))
    rules.append(_sweep_a_rule("review_key", f"""
color:{t.TEXT_TERTIARY};
"""))
    return "\n".join(rules)

_sweep_a_builders.append(_sweep_a_face_review_stylesheet)

# --- SWEEP_A (gate_widget.py)
def _sweep_a_gate_widget_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    s = lambda px: max(t.FONT_FLOOR_PX, t.scaled(px, scale))  # noqa: E731
    # bc-wave BC-6a: the proposal CARD rules (badge / operation / agent /
    # description / critical / countdown / reject / approve / card /
    # unreachable / flash / decision countdown - twelve hue buckets, F4) are
    # gone; the card is a DsCard dressed by the design-system sheet. What
    # stays is the Work-face fold: header, body, integrity row.
    rules = []
    rules.append(_sweep_a_rule("gate_header", f"""
QPushButton {{  background: transparent; color: {t.SLATE}; border: none; text-align: left; min-height: {t.SPACE_LG}px; padding: {t.SPACE_XS}px {t.SPACE_SM}px;  font-size: {s(t.SIZE_LABEL)}px; }}
QPushButton:hover {{  color: {t.SIGNAL}; }}
"""))
    rules.append(_sweep_a_rule("gate_body", f"""
background: {t.GROUND}; border: 1px solid {t.GRAPHITE}; border-radius: {t.RADIUS_SM}px;
"""))
    rules.append(_sweep_a_rule("gate_integrity", f"""
background: {t.GROUND}; border-top: 1px solid {t.GRAPHITE};
"""))
    rules.append(_sweep_a_rule("gate_fidelity_label", f"""
color: {t.SILVER};  font-size: {s(t.SIZE_LABEL)}px; border: none;
"""))
    rules.append(_sweep_a_rule("gate_separator", f"""
color: {t.GRAPHITE}; border: none;
"""))
    rules.append(_sweep_a_rule("gate_counts", f"""
color: {t.SLATE};  font-size: {s(t.SIZE_LABEL)}px; border: none;
"""))
    for color in (t.SIGNAL, t.GROW, t.ERROR, t.WARN, t.FIRE, t.SLATE,
                  t.GRAPHITE, t.TEXT_SECONDARY, t.TEXT_TERTIARY, t.TEXT_BRIGHT):
        rules.append(_sweep_a_rule("gate_violations", f"""
color: {color};  font-size: {s(t.SIZE_LABEL)}px; border: none;
""", color=color))
    for color in (t.SIGNAL, t.GROW, t.ERROR, t.WARN, t.FIRE, t.SLATE,
                  t.GRAPHITE, t.TEXT_SECONDARY, t.TEXT_TERTIARY, t.TEXT_BRIGHT):
        rules.append(_sweep_a_rule("gate_fidelity_dot", f"""
color: {color}; font-size: {s(t.GLYPH_SM)}px; border: none;
""", color=color))
    return "\n".join(rules)

_sweep_a_builders.append(_sweep_a_gate_widget_stylesheet)

def sweep_a_refresh_rhythm(widget):
    """New proposal layouts inherit the enclosing composed density."""
    from . import rhythm

    ancestor = widget
    density = None
    while ancestor is not None and not density:
        density = ancestor.property("density")
        ancestor = ancestor.parentWidget()
    rhythm.apply(widget, density or "standard")

# --- SWEEP_A (context_bar.py)
def _sweep_a_context_bar_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    s = lambda px: max(t.FONT_FLOOR_PX, t.scaled(px, scale))  # noqa: E731
    rules = []
    rules.append(_sweep_a_rule("context_root", f"""
QWidget#context_bar_v2 {{  background: transparent;}}
"""))
    # D1 (READABILITY.md 2026-09-15): these five rules were the only ones in the
    # sheet emitting `pt`. Measured offscreen under Houdini 22.0.400 at 96 DPI,
    # QFontInfo(label.font()).pixelSize():
    #     11pt  -> 15px   11px -> 11px      (SIZE_LABEL, the SMALLEST token,
    #                                        was rendering at SIZE_TITLE)
    #     9.0pt -> 12px   12px -> 12px      (SIZE_UI, unchanged on screen)
    # `SIZE_UI * 3 / 4` was the px->pt conversion written into the value, so the
    # intended token there was always SIZE_UI; it is now said in px. Only the
    # breadcrumb moves, and it moves back to the token it always named.
    rules.append(_sweep_a_rule("context_breadcrumb", f"""
color: {t.SIGNAL}; font-size: {s(t.SIZE_LABEL)}px;  background: transparent;
"""))
    for color in (t.SIGNAL, t.GROW, t.ERROR, t.WARN, t.FIRE, t.SLATE,
                  t.GRAPHITE, t.TEXT_SECONDARY, t.TEXT_TERTIARY, t.TEXT_BRIGHT):
        rules.append(_sweep_a_rule("context_memory", f"""
color: {color}; font-size: {s(t.SIZE_UI)}px;  background: transparent; padding: 0 4px;
""", color=color))
    for color in (t.SIGNAL, t.GROW, t.ERROR, t.WARN, t.FIRE, t.SLATE,
                  t.GRAPHITE, t.TEXT_SECONDARY, t.TEXT_TERTIARY, t.TEXT_BRIGHT):
        rules.append(_sweep_a_rule("context_health", f"""
color: {color}; font-size: {s(t.SIZE_UI)}px;  background: transparent;
""", color=color))
    rules.append(_sweep_a_rule("context_actions", f"""
background: transparent;
"""))
    rules.append(_sweep_a_rule("context_action", f"""
QPushButton {{  background: {t.NEAR_BLACK}; color: {t.TEXT_PRIMARY}; border: 1px solid {t.CARBON};  border-radius: 4px; padding: 2px 8px;  font-size: {s(t.SIZE_UI)}px; }}
QPushButton:hover {{  background: {t.HOVER_BG}; border-color: {t.FIRE};}}
QPushButton:pressed {{  background: {t.GRAPHITE};}}
"""))
    rules.append(_sweep_a_rule("context_frame", f"""
color: {t.TEXT_SECONDARY}; font-size: {s(t.SIZE_UI)}px;  background: transparent;
"""))
    return "\n".join(rules)

_sweep_a_builders.append(_sweep_a_context_bar_stylesheet)

# --- SWEEP_A (face_work.py)
def _sweep_a_face_work_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    s = lambda px: max(t.FONT_FLOOR_PX, t.scaled(px, scale))  # noqa: E731
    rules = []
    rules.append(_sweep_a_rule("work_status", f"""
color:{t.TEXT_SECONDARY};
"""))
    rules.append(_sweep_a_rule("work_note", f"""
color:{t.TEXT_TERTIARY};
"""))
    for color in (t.SIGNAL, t.GROW, t.ERROR, t.WARN, t.FIRE, t.SLATE,
                  t.GRAPHITE, t.TEXT_SECONDARY, t.TEXT_TERTIARY, t.TEXT_BRIGHT):
        rules.append(_sweep_a_rule("work_step", f"""
color:{color};
""", color=color))
    return "\n".join(rules)

_sweep_a_builders.append(_sweep_a_face_work_stylesheet)

# --- SWEEP_A (quick_actions.py)
def _sweep_a_quick_actions_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    s = lambda px: max(t.FONT_FLOOR_PX, t.scaled(px, scale))  # noqa: E731
    rules = []
    rules.append(_sweep_a_rule("quick_chevron", f"""
QPushButton {{  background: transparent; border: none; color: {t.TEXT_SECONDARY}; font-size: {s(t.GLYPH_SM)}px; }}
QPushButton:hover {{  color: {t.SIGNAL}; }}
"""))
    rules.append(_sweep_a_rule("quick_pill", f"""
QPushButton {{  background: {t.CARBON};  color: {t.BONE};  border: 1px solid {t.GRAPHITE};  border-radius: 14px;  padding: 7px 12px; font-size: {s(t.SIZE_LABEL)}px;}}
QPushButton:hover {{  background: {t.HOVER_BG};  border-color: {t.SIGNAL};  color: {t.WHITE};}}
QPushButton:pressed {{  background: rgba(0, 212, 255, 0.15);  border-color: {t.SIGNAL};  color: {t.SIGNAL};}}
"""))
    return "\n".join(rules)

_sweep_a_builders.append(_sweep_a_quick_actions_stylesheet)
# --- END SWEEP_A


# --- SWEEP_B (hda_views, tool_palette, command_palette, working_indicator)
# Append-only: preserve LEVER's generator and chain any earlier sweep blocks.




def _sweep_b_stylesheet(scale):
    s = lambda px: max(t.FONT_FLOOR_PX, t.scaled(px, scale))  # noqa: E731
    return f"""
/* ---- SWEEP_B: HDA views ------------------------------------- */
QLabel#DsHdaContextLabel, QLabel#DsHdaDetail, QLabel#DsHdaValidation {{
    color: {t.TEXT_TERTIARY}; font-size: {s(t.SIZE_SMALL)}px;
}}
QCheckBox#DsHdaOption {{ color: {t.TEXT_SECONDARY}; font-size: {s(t.SIZE_BODY)}px; min-height: {t.SPACE_32}px; }}
QLabel#DsHdaStage, QLabel#DsHdaStatus {{
    color: {t.TEXT_PRIMARY}; font-size: {s(t.SIZE_TITLE)}px;
    font-weight: {t.WEIGHT_SEMIBOLD};
}}
QLabel#DsHdaStatus[status="success"] {{ color: {t.GROW}; }}
QLabel#DsHdaStatus[status="error"] {{ color: {t.ERROR}; }}
QLabel#DsHdaStageDot {{ color: {t.TEXT_DISABLED}; font-size: {s(t.SIZE_LABEL)}px; }}
QLabel#DsHdaStageDot[stage="complete"] {{ color: {t.GROW}; }}
QLabel#DsHdaStageDot[stage="active"] {{ color: {t.FIRE}; font-size: {s(t.SIZE_SMALL)}px; }}
QLabel#DsHdaPath {{
    color: {t.TEXT_PRIMARY}; font-size: {s(t.SIZE_BODY)}px;
    padding: {t.SPACE_SM}px {t.SPACE_12}px; border-radius: {t.RADIUS_SM}px;
}}
QLabel#DsHdaPath[status="success"] {{ color: {t.GROW}; background: {t.rgba(t.GROW, 0.06)}; }}
QLabel#DsHdaPath[status="error"] {{ color: {t.ERROR}; background: {t.rgba(t.ERROR, 0.06)}; }}
QTextEdit#DsHdaPrompt {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_12}px; font-size: {s(t.SIZE_BODY)}px;
    selection-background-color: {t.SIGNAL_TINT};
}}
QTextEdit#DsHdaPrompt:focus {{ border-color: {t.SIGNAL}; }}
QComboBox#DsHdaContext {{
    background: {t.SURFACE}; color: {t.TEXT_SECONDARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_XS}px {t.SPACE_SM}px; font-size: {s(t.SIZE_BODY)}px;
}}
QPushButton#DsHdaGenerate {{
    background: {t.SIGNAL}; color: {t.TEXT_ON_ACCENT};
    border: none; border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_SM}px {t.SPACE_LG}px;
    font-size: {s(t.SIZE_BODY)}px; font-weight: {t.WEIGHT_SEMIBOLD};
}}
QPushButton#DsHdaGenerate:hover {{ background: {t.SIGNAL_HOVER}; }}
QPushButton#DsHdaGenerate:pressed {{ background: {t.SIGNAL_PRESS}; }}
QPushButton#DsHdaAction, QPushButton#DsHdaCancel {{
    background: {t.SURFACE}; color: {t.TEXT_SECONDARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_SM}px; font-size: {s(t.SIZE_BODY)}px;
}}
QPushButton#DsHdaCancel {{ background: transparent; color: {t.TEXT_TERTIARY}; }}
QPushButton#DsHdaAction:hover, QPushButton#DsHdaCancel:hover {{
    border-color: {t.SIGNAL}; color: {t.TEXT_PRIMARY};
}}
QProgressBar#DsHdaProgress {{ background: {t.GROUND}; border: none; border-radius: {t.RADIUS_SM}px; }}
QProgressBar#DsHdaProgress::chunk {{ background: {t.FIRE}; border-radius: {t.RADIUS_SM}px; }}
QTableWidget#DsHdaParameters {{
    background: {t.SURFACE}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; gridline-color: {t.BORDER}; font-size: {s(t.SIZE_BODY)}px;
}}
QTableWidget#DsHdaParameters::item {{ padding: {t.SPACE_XS}px; }}
QTableWidget#DsHdaParameters QHeaderView::section {{
    background: {t.RAISED}; color: {t.TEXT_PRIMARY};
    padding: {t.SPACE_XS}px; border: none; font-weight: {t.WEIGHT_SEMIBOLD};
}}

/* ---- SWEEP_B: tool_palette ---------------------------------- */
#DsRoot[panel_popup="tool"] {{ padding: {t.SPACE_SM}px; }}
#DsRoot[panel_popup="tool"] QLabel#DsPaletteAxis {{ color: {t.TEXT_TERTIARY}; }}

/* ---- SWEEP_B: command_palette ------------------------------- */
#DsRoot[panel_popup="command"] {{ background: transparent; }}
QFrame#PaletteContainer {{
    background: {t.SURFACE}; border: 1px solid {t.BORDER};
    border-radius: {t.RADIUS_MD}px; padding: {t.SPACE_SM}px;
}}
QLineEdit#DsCommandSearch {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid transparent; border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_SM}px; font-size: {s(t.SIZE_BODY)}px;
}}
QLineEdit#DsCommandSearch:focus {{ border-color: {t.CONTROL_OUTLINE}; }}
QFrame#DsCommandDivider {{ color: {t.BORDER}; background: {t.BORDER}; border: none; }}
QListWidget#DsCommandResults {{
    background: transparent; color: {t.TEXT_PRIMARY};
    border: none; outline: none; font-size: {s(t.SIZE_BODY)}px;
}}
/* ::item box + padding: the shared DsList / DsCommandResults rule (BC-3). */
QListWidget#DsCommandResults::item:selected {{ background: {t.SIGNAL_TINT}; }}
QListWidget#DsCommandResults::item:hover {{ background: {t.HOVER_BG}; }}

/* ---- SWEEP_B: working_indicator (the existing STATUS grammar) */
QLabel#workingIndicatorDot[working_state="busy"],
QLabel#workingIndicatorText[working_state="busy"] {{ color: {t.STATUS["working"][0]}; }}
QLabel#workingIndicatorDot[working_state="stalled"],
QLabel#workingIndicatorText[working_state="stalled"] {{ color: {t.STATUS["warning"][0]}; }}

/* ---- landing r3 (RULING-1b): health_strip cells - one rule replaces the
   per-label inline sheet; the mono family travels by QFont (fontload). */
#health_strip QLabel {{ font-size: {s(t.SIZE_SMALL)}px; background: transparent; }}
"""


def set_sweep_b_state(widget, name, value):
    """Refresh a migrated leaf's QSS selector after a real state transition."""
    widget.setProperty(name, value)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def prepare_sweep_b_popup(root, scale=t.FONT_SCALE_DEFAULT):
    """Central sheet installation for the two separate popup windows.

    Copy the opener's current density on each opening, then run both appliers.
    No private inline sheet or hard minimum wider than the opener's dock.
    """
    from . import rhythm

    density = root.property("density") or "standard"
    parent = root.parentWidget()
    ancestor = parent
    while ancestor is not None:
        if ancestor.property("density"):
            density = ancestor.property("density")
            break
        ancestor = ancestor.parentWidget()
    root.setProperty("density", density)
    root.setStyleSheet(stylesheet(scale))
    rhythm.apply(root, density)
    screen = root.screen()
    if screen is not None:
        available = screen.availableGeometry()
        width = min(root.width(), available.width())
        height = min(root.height(), available.height())
        if parent is not None:
            width = min(width, parent.width())
        root.resize(width, height)
    from . import submenus
    submenus.prepare(root, scale)
def ensure_sweep_b_view(root):
    """Give an HDA view the central sheet when hosted by the legacy entry.

    Check after reparenting, at show time. A modern DsRoot supplies the sheet
    by inheritance; the old Chat/HDA entry has only legacy selectors. Its
    existing view becomes the styling root without constructing a widget.
    """
    from . import rhythm

    ancestor = root.parentWidget()
    while ancestor is not None:
        if ancestor.objectName() == "DsRoot":
            return
        ancestor = ancestor.parentWidget()
    root.setObjectName("DsRoot")
    root.setStyleSheet(stylesheet())
    rhythm.apply(root, root.property("density") or "standard")
# --- END SWEEP_B


# --- FIRST_SESSION (connection setup)
def prepare_connection_dialog(root, scale=t.FONT_SCALE_DEFAULT):
    """Install the central sheet on the connection dialog's separate window."""
    root.setStyleSheet(stylesheet(scale))
    from . import submenus
    submenus.prepare(root, scale, kind="connection")


def prepare_selection_inspector(root, scale=t.FONT_SCALE_DEFAULT):
    """Scoped native inspector controls use the panel's current host palette."""
    gutter = t.scaled(t.SPACE_MD, scale)
    root.layout().setContentsMargins(gutter, gutter, gutter, gutter)
    root.layout().setSpacing(t.scaled(t.SPACE_SM, scale))
    root._page.layout().setContentsMargins(0, 0, t.scaled(t.SPACE_XS, scale), 0)
    root._page.layout().setSpacing(t.scaled(t.SPACE_SM, scale))
    root._action_layout.setSpacing(t.scaled(t.SPACE_XS, scale))
    root.setStyleSheet(stylesheet(scale) + f"""
#DsRoot[panel_popup="selection_inspector"] QWidget#DsSelectionPage,
#DsRoot[panel_popup="selection_inspector"] QWidget#DsSelectionViewport,
#DsRoot[panel_popup="selection_inspector"] QScrollArea#DsSelectionScroll {{
    background: {t.PANEL}; border: none;
}}
#DsRoot[panel_popup="selection_inspector"] QPlainTextEdit,
#DsRoot[panel_popup="selection_inspector"] QTreeWidget,
#DsRoot[panel_popup="selection_inspector"] QComboBox,
#DsRoot[panel_popup="selection_inspector"] QSpinBox {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {t.scaled(t.SPACE_XS, scale)}px;
    font-size: {t.scaled(t.SIZE_BODY, scale)}px;
    selection-background-color: {t.SIGNAL_TINT_STRONG}; selection-color: {t.TEXT_PRIMARY};
}}
#DsRoot[panel_popup="selection_inspector"] QHeaderView::section {{
    background: {t.SURFACE}; color: {t.TEXT_SECONDARY}; border: none;
    padding: {t.scaled(t.SPACE_XS, scale)}px; font-size: {t.scaled(t.SIZE_BODY, scale)}px;
}}
#DsRoot[panel_popup="selection_inspector"] QHeaderView {{ background: {t.SURFACE}; }}
#DsRoot[panel_popup="selection_inspector"] QScrollBar:horizontal {{
    background: {t.SURFACE}; border: none; height: {t.scaled(t.SIZE_BODY, scale)}px; margin: 0;
}}
#DsRoot[panel_popup="selection_inspector"] QScrollBar::handle:horizontal {{
    background: {t.TEXT_TERTIARY}; min-width: {t.scaled(t.SPACE_LG, scale)}px;
}}
#DsRoot[panel_popup="selection_inspector"] QScrollBar::add-line:horizontal,
#DsRoot[panel_popup="selection_inspector"] QScrollBar::sub-line:horizontal {{ width: 0; }}
#DsRoot[panel_popup="selection_inspector"] QScrollBar::add-page:horizontal,
#DsRoot[panel_popup="selection_inspector"] QScrollBar::sub-page:horizontal {{ background: {t.SURFACE}; }}
#DsRoot[panel_popup="selection_inspector"] QTreeWidget::item {{
    padding-top: {t.scaled(t.SPACE_XS, scale)}px; padding-bottom: {t.scaled(t.SPACE_XS, scale)}px;
}}
#DsRoot[panel_popup="selection_inspector"] QComboBox QAbstractItemView {{
    background: {t.PANEL}; color: {t.TEXT_PRIMARY};
    selection-background-color: {t.SIGNAL}; selection-color: {t.TEXT_ON_ACCENT};
}}
""")
    from . import submenus
    submenus.prepare(root, scale)


def _connection_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    """First-session selectors extend the shared sheet without changing it."""
    return f"""
QComboBox#DsConnectionSelect {{
    background: {t.GROUND}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.GRAPHITE}; padding: {t.SPACE_SM}px;
    min-height: {t.scaled(t.SIZE_BODY * 2, scale)}px;
}}
QComboBox#DsConnectionSelect QAbstractItemView {{
    background: {t.PANEL}; color: {t.TEXT_PRIMARY};
    selection-background-color: {t.SIGNAL}; selection-color: {t.TEXT_ON_ACCENT};
}}
"""




# --- END FIRST_SESSION


# --- SAVED_RECIPES (local library)
def prepare_saved_recipes_dialog(root, scale=t.FONT_SCALE_DEFAULT):
    """Install the shared sheet for the recipe dialog's separate window."""
    root.setStyleSheet(stylesheet(scale))
    from . import submenus
    submenus.prepare(root, scale)


def _recipe_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    """Scoped native recipe controls share the panel's readable type and palette."""
    return f"""
#DsRoot[panel_popup="recipes"] QPlainTextEdit,
#DsRoot[panel_popup="recipes"] QListWidget {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_SM}px; font-size: {t.scaled(t.SIZE_BODY, scale)}px;
    selection-background-color: {t.SIGNAL_TINT_STRONG};
    selection-color: {t.TEXT_PRIMARY};
}}
#DsRoot[panel_popup="recipes"] QListWidget::item {{ padding: {t.SPACE_SM}px; }}
#DsRoot[panel_popup="recipes"] QCheckBox,
#DsRoot[panel_popup="recipes"] QTabBar {{
    color: {t.TEXT_PRIMARY}; font-size: {t.scaled(t.SIZE_BODY, scale)}px;
}}
#DsRoot[panel_popup="recipes"] QTabBar::tab {{
    background: {t.PANEL}; padding: {t.SPACE_SM}px {t.SPACE_MD}px;
    border-bottom: 2px solid transparent;
}}
#DsRoot[panel_popup="recipes"] QTabBar::tab:selected {{
    color: {t.TEXT_ACCENT}; border-bottom-color: {t.SIGNAL};
}}
#DsRoot[panel_popup="recipes"] QTabWidget::pane {{ border: none; }}
#DsRoot[panel_popup="recipes"] QWidget#DsRecipePage,
#DsRoot[panel_popup="recipes"] QScrollArea#DsRecipeScroll {{ background: {t.PANEL}; }}
"""




# --- END SAVED_RECIPES


# --- MODEL_RULES (scoped project permissions)
def prepare_model_rules_dialog(root, scale=t.FONT_SCALE_DEFAULT):
    root.setStyleSheet(stylesheet(scale))
    from . import submenus
    submenus.prepare(root, scale)




def _model_rules_section(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    return f"""
#DsRoot[panel_popup="model_rules"] QPlainTextEdit#DsRulesPath,
#DsRoot[panel_popup="model_rules"] QListWidget {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    font-size: {t.scaled(t.SIZE_BODY, scale)}px;
}}
#DsRoot[panel_popup="model_rules"] QListWidget::item {{ padding: {t.SPACE_SM}px; }}
#DsRoot[panel_popup="model_rules"] QCheckBox {{
    color: {t.TEXT_PRIMARY}; font-size: {t.scaled(t.SIZE_BODY, scale)}px;
}}
#DsRoot[panel_popup="model_rules"] QWidget#DsRulesPage,
#DsRoot[panel_popup="model_rules"] QScrollArea#DsRulesScroll {{ background: {t.PANEL}; }}
"""
# --- END MODEL_RULES

# --- LOCAL_EVENTS
def prepare_events_dialog(root, scale=t.FONT_SCALE_DEFAULT):
    """Apply the common panel sheet at the native popup boundary."""
    root.setStyleSheet(stylesheet(scale))
    from . import submenus
    submenus.prepare(root, scale)




def _local_events_section(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    return f"""
#DsRoot[panel_popup="notifications"] QListWidget,
#DsRoot[panel_popup="notifications"] QPlainTextEdit {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    font-size: {t.scaled(t.SIZE_BODY, scale)}px;
}}
#DsRoot[panel_popup="notifications"] QListWidget::item {{ padding: {t.SPACE_SM}px; }}
#DsRoot[panel_popup="notifications"] QListWidget::item:selected {{
    background: {t.GRAPHITE}; color: {t.TEXT_PRIMARY};
}}
#DsRoot[panel_popup="notifications"] QCheckBox {{
    color: {t.TEXT_PRIMARY}; font-size: {t.scaled(t.SIZE_BODY, scale)}px;
}}
#DsRoot[panel_popup="notifications"] QWidget#DsEventsPage,
#DsRoot[panel_popup="notifications"] QWidget#DsEventsViewport,
#DsRoot[panel_popup="notifications"] QScrollArea#DsEventsScroll {{ background: {t.PANEL}; border: none; }}
"""
# --- END LOCAL_EVENTS


# --- RENDER_WORKSPACE (detached TOPs jobs)
def prepare_render_dialog(root, scale=t.FONT_SCALE_DEFAULT):
    """Give the separate Render window the shared type, palette and focus cues."""
    root.setStyleSheet(stylesheet(scale) + f"""
#DsRoot[panel_popup="render"] QLineEdit,
#DsRoot[panel_popup="render"] QComboBox,
#DsRoot[panel_popup="render"] QSpinBox,
#DsRoot[panel_popup="render"] QPlainTextEdit {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {t.SPACE_SM}px; font-size: {t.scaled(t.SIZE_BODY, scale)}px;
    selection-background-color: {t.SIGNAL}; selection-color: {t.TEXT_ON_ACCENT};
}}
#DsRoot[panel_popup="render"] QLineEdit:focus,
#DsRoot[panel_popup="render"] QComboBox:focus,
#DsRoot[panel_popup="render"] QSpinBox:focus {{ border-color: {t.SIGNAL}; }}
#DsRoot[panel_popup="render"] QComboBox QAbstractItemView {{
    background: {t.PANEL}; color: {t.TEXT_PRIMARY};
    font-size: {t.scaled(t.SIZE_BODY, scale)}px;
    selection-background-color: {t.SIGNAL}; selection-color: {t.TEXT_ON_ACCENT};
}}
#DsRoot[panel_popup="render"] QWidget#DsRenderPage,
#DsRoot[panel_popup="render"] QWidget#DsRenderSettings,
#DsRoot[panel_popup="render"] QScrollArea#DsRenderScroll {{ background: {t.PANEL}; border: none; }}
""")
    from . import submenus
    submenus.prepare(root, scale)
# --- END RENDER_WORKSPACE


# --- EDITORIAL_PANEL (model choice and composition)


def _editorial_section(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    return f"""
/* Native menu scrolling keeps large local-model lists on one screen. */
QMenu#DsModelMenu {{
    menu-scrollable: 1;
    padding: {t.SPACE_SM}px;
}}
QMenu#DsModelMenu::item {{
    min-height: {t.scaled(t.SPACE_MD, scale)}px;
    padding: {t.scaled(t.SPACE_12, scale)}px {t.scaled(t.SPACE_MD, scale)}px;
}}
QMenu#DsModelMenu::separator {{
    height: 1px; background: {t.BORDER};
    margin: {t.SPACE_SM}px {t.SPACE_MD}px;
}}
QMenu#DsModelMenu::scroller {{ height: {t.scaled(t.SPACE_LG, scale)}px; }}
QWidget#DsConversationInvitation {{ background: {t.PANEL}; }}
QWidget#DsConversationInvitation QLabel {{ background: {t.PANEL}; }}
QWidget#DsConversationInvitation QLabel[role="body"] {{ color: {t.TEXT_SECONDARY}; }}
QPushButton#DsComposerAttach {{
    background: {t.PANEL}; color: {t.TEXT_SECONDARY}; border: 1px solid {t.BORDER};
    border-radius: {t.scaled(8, scale)}px;
    padding: {t.scaled(6, scale)}px 10px;
}}
QPushButton#DsComposerAttach:hover {{ background: {t.HOVER_BG}; color: {t.TEXT_PRIMARY}; }}
QPushButton#DsComposerAttach:pressed {{ background: {t.PRESS_BG}; }}
QPushButton#DsComposerAttach:focus {{ border: 1px solid {t.CONTROL_OUTLINE}; }}
QPushButton#DsComposerAttach:disabled {{ background: {t.DISABLED_BG}; color: {t.TEXT_DISABLED}; }}
/* The turn receipt is type on the panel, under one hairline. */
QWidget#DsTurnReceipt {{ background: {t.PANEL}; border-top: 1px solid {t.BORDER_STRONG}; }}
QLabel#DsReceiptStamp {{ color: {t.TEXT_PRIMARY}; }}
QLabel#DsReceiptSource {{ color: {t.TEXT_TERTIARY}; }}
QLabel#DsComposerHint {{
    color: {t.TEXT_SECONDARY};
    padding: {t.scaled(t.SPACE_12 // 2, scale)}px 0;
}}
/* Stop shares Send's coral action family, retaining its compact height. */
QPushButton#DsStop {{
    background: {t.WARM}; color: {t.TEXT_ON_ACCENT};
    border-radius: {t.RADIUS_LG}px; border-bottom-right-radius: {t.RADIUS_SM}px;
    font-size: {t.scaled(t.SIZE_SMALL, scale)}px; font-weight: {t.WEIGHT_MEDIUM};
    min-height: {t.scaled(t.SPACE_MD + t.SPACE_XS, scale)}px;
    max-height: {t.scaled(t.SPACE_MD + t.SPACE_XS, scale)}px;
    padding: 0 {t.scaled(t.SPACE_SM, scale)}px;
}}
QPushButton#DsStop:hover {{ background: {t.WARM_HOVER}; }}
QPushButton#DsStop:pressed {{ background: {t.WARM_PRESS}; }}
QPushButton#DsStop:disabled {{ background: {t.DISABLED_BG}; color: {t.TEXT_DISABLED}; }}
QScrollArea#DsConnectionScroll, QWidget#DsConnectionViewport,
QWidget#DsConnectionPage, QGroupBox#DsJevRouting {{
    background: {t.PANEL}; color: {t.TEXT_PRIMARY};
}}
QGroupBox#DsJevRouting {{
    border: 1px solid {t.BORDER}; margin-top: {t.SPACE_MD}px;
    padding: {t.SPACE_MD}px {t.SPACE_SM}px {t.SPACE_SM}px;
    font-size: {t.scaled(t.SIZE_BODY, scale)}px;
}}
QGroupBox#DsJevRouting::title {{
    subcontrol-origin: margin; subcontrol-position: top left;
    left: {t.SPACE_SM}px; background: {t.PANEL}; color: {t.TEXT_PRIMARY};
}}
"""
# --- END EDITORIAL_PANEL

# --- SETUP_LIST (recipe_picker.py)
def _setup_list_section(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    from pathlib import Path
    s = lambda px: t.scaled(px, scale)
    root = "QWidget#DsSetupList"
    arrow = (Path(__file__).parent / "icons" / "chevron-down.svg").as_posix()
    return f"""
{root}, {root} QScrollArea, QWidget#DsSetupPage {{ background: {t.PANEL}; border: none; }}
{root} QComboBox, {root} QLineEdit {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {s(t.SPACE_XS)}px {s(t.SPACE_SM)}px;
    min-height: {s(t.SPACE_MD + t.SPACE_XS)}px; font-size: {s(t.SIZE_BODY)}px;
}}
{root} QComboBox::drop-down {{ border: none; width: {s(t.SPACE_LG)}px; }}
{root} QComboBox::down-arrow {{ image: url("{arrow}"); width: {s(t.SPACE_12)}px; height: {s(t.SPACE_12)}px; }}
{root} QComboBox QLineEdit {{ border: none; padding: 0; min-height: 0; }}
{root} QComboBox:focus, {root} QLineEdit:focus {{ border-color: {t.CONTROL_OUTLINE}; }}
{root} QComboBox QLineEdit:focus {{ border: none; }}
{root} QComboBox QAbstractItemView {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; selection-background-color: {t.HOVER_BG};
    selection-color: {t.TEXT_PRIMARY};
}}
{root} QPushButton#DsButton[variant="primary"] {{ background: {t.WARM}; color: {t.TEXT_ON_ACCENT}; }}
{root} QPushButton#DsButton[variant="primary"]:hover {{ background: {t.WARM_HOVER}; }}
{root} QPushButton#DsButton[variant="primary"]:pressed {{ background: {t.WARM_PRESS}; }}
{root} QPushButton#DsButton[variant="primary"]:disabled {{ background: {t.DISABLED_BG}; color: {t.TEXT_DISABLED}; }}
"""
# --- END SETUP_LIST


# --- PROVIDER_MODEL_PICKER


def _model_picker_section(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    return f"""
QWidget#DsModelPicker {{
    background: {t.PANEL}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER_STRONG}; border-radius: 20px; border-bottom-right-radius: 6px;
}}
QWidget#DsModelPicker QLabel {{ background: transparent; border: none; }}
QLabel#DsModelCurrent {{ color: {t.MODEL_ACCENT}; }}
QLabel#DsModelDiscovery {{ color: {t.TEXT_SECONDARY}; }}
QLineEdit#DsModelSearch {{
    background: {t.GROUND}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER_STRONG}; border-radius: 11px; border-bottom-right-radius: 5px;
    padding: {t.scaled(t.SPACE_12, scale)}px {t.scaled(t.SPACE_MD, scale)}px;
    selection-background-color: {t.MODEL_ACCENT}; selection-color: {t.TEXT_ON_ACCENT};
}}
QLineEdit#DsModelSearch:focus {{ border-color: {t.CONTROL_OUTLINE}; }}
QListWidget#DsModelList {{
    background: {t.PANEL}; color: {t.TEXT_PRIMARY};
    border: none; outline: none;
}}
"""

# COMPOSER (hour-3 M3). It lives inside the last panel fence because
# submenu_stylesheet must stay the module's final statement
# (test_panel_sweep_b_widgets.py extension contract).
# One ordered list replaces eight `stylesheet = <wrapper of stylesheet>` rebinds.
# Order and separators are exactly the former chain's; the composed string is
# byte-identical (pinned by tests/panel/test_qss_one_composer.py goldens).
# The core sheet keeps its name at the top of the module because it sits in
# the append-only prefix test_panel_sweep_a.py guards; _sweep_a_base_stylesheet
# is the stable handle to it.
_SECTIONS = (
    ("\n", _sweep_a_section),        # SWEEP_A
    ("", _sweep_b_stylesheet),       # SWEEP_B
    ("\n", _connection_stylesheet),  # FIRST_SESSION
    ("\n", _recipe_stylesheet),      # SAVED_RECIPES
    ("", _model_rules_section),      # MODEL_RULES
    ("", _local_events_section),     # LOCAL_EVENTS
    ("", _editorial_section),        # EDITORIAL_PANEL
    ("", _setup_list_section),       # SETUP_LIST
    ("", _model_picker_section),     # PROVIDER_MODEL_PICKER
)


def stylesheet(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    return _sweep_a_base_stylesheet(scale) + "".join(
        sep + build(scale) for sep, build in _SECTIONS)


# --- END PROVIDER_MODEL_PICKER


def submenu_stylesheet(scale=t.FONT_SCALE_DEFAULT):
    """The approved panel vocabulary, scoped to secondary windows only."""
    from pathlib import Path
    s = lambda px: t.scaled(px, scale)
    arrow = (Path(__file__).parent / 'icons' / 'chevron-down.svg').as_posix()
    check = (Path(__file__).parent / 'icons' / 'check.svg').as_posix()
    roots = ('#DsRoot[synapse_submenu="true"][panel_popup]',
             '#DsModelPicker[synapse_submenu="true"]')
    def rule(leaf, body):
        return ',\n'.join(root + ' ' + leaf for root in roots) + ' {' + body + '}\n'
    sheet = rule('QPushButton#DsButton', f'''
        background: {t.GROUND}; color: {t.TEXT_SECONDARY};
        border: 1px solid {t.BORDER}; border-radius: {s(9)}px;
        padding: {s(7)}px 12px; font-size: {s(t.SIZE_UI)}px;
        font-weight: {t.WEIGHT_MEDIUM};''')
    sheet += rule('QPushButton#DsButton:hover', f'background: {t.HOVER_BG}; color: {t.TEXT_PRIMARY};')
    sheet += rule('QPushButton#DsButton:pressed', f'background: {t.PRESS_BG};')
    sheet += rule('QPushButton#DsButton[variant="primary"]', f'background: {t.WARM}; color: {t.TEXT_ON_ACCENT}; border-color: {t.WARM};')
    sheet += rule('QPushButton#DsButton[variant="primary"]:hover', f'background: {t.WARM_HOVER};')
    sheet += rule('QPushButton#DsButton[variant="primary"]:pressed', f'background: {t.WARM_PRESS};')
    sheet += rule('QPushButton#DsButton[variant="danger"]', f'color: {t.ERROR}; border-color: {t.ERROR};')
    sheet += rule('QPushButton#DsButton:focus', f'border-color: {t.CONTROL_OUTLINE};')
    sheet += rule('QPushButton#DsButton:disabled', f'background: {t.DISABLED_BG}; color: {t.TEXT_DISABLED}; border-color: {t.BORDER};')
    for field in ('QLineEdit', 'QLineEdit#DsField', 'QLineEdit#DsModelSearch',
                  'QComboBox', 'QComboBox:editable', 'QComboBox#DsConnectionSelect',
                  'QComboBox#DsConnectionSelect:editable', 'QSpinBox',
                  'QPlainTextEdit', 'QPlainTextEdit#DsRulesPath', 'QListWidget',
                  'QListWidget#DsList', 'QTreeWidget'):
        sheet += rule(field, f'''background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
            border: 1px solid {t.BORDER}; border-radius: {s(8)}px;
            padding: {s(6)}px 10px; font-size: {s(t.SIZE_UI)}px;
            selection-background-color: {t.MODEL_SELECTION}; selection-color: {t.TEXT_PRIMARY};''')
        sheet += rule(field + ':focus', f'border-color: {t.CONTROL_OUTLINE};')
    # An editable combo owns its inset; its embedded editor must not draw a second field.
    sheet += rule('QComboBox QLineEdit', 'border: none; border-radius: 0; padding: 0; background: transparent;')
    sheet += rule('QComboBox QLineEdit#DsField', 'border: none; border-radius: 0; padding: 0; background: transparent;')
    sheet += rule('QComboBox::drop-down', f'border: none; background: transparent; width: {s(18)}px;')
    sheet += rule('QComboBox::down-arrow', f'image: url("{arrow}"); width: {s(10)}px; height: {s(10)}px;')
    sheet += rule('QComboBox QAbstractItemView', f'background: {t.PANEL}; color: {t.TEXT_PRIMARY}; selection-background-color: {t.MODEL_SELECTION}; selection-color: {t.TEXT_PRIMARY};')
    sheet += rule('QListWidget::item', f'padding: {s(6)}px 10px; border-radius: {s(6)}px;')
    sheet += rule('QListWidget::item:selected', f'background: {t.MODEL_SELECTION}; color: {t.TEXT_PRIMARY};')
    sheet += rule('QListWidget::item:hover', f'background: {t.HOVER_BG};')
    sheet += rule('QPushButton#DsChip', f'''background: {t.GROUND}; color: {t.TEXT_SECONDARY};
        border: 1px solid {t.BORDER}; border-radius: {s(6)}px; padding: {s(4)}px 6px;''')
    sheet += rule('QPushButton#DsChip[active="true"]', f'background: {t.MODEL_SELECTION}; color: {t.MODEL_ACCENT}; border-color: {t.CONTROL_OUTLINE};')
    sheet += rule('QPushButton#DsChip:hover', f'background: {t.HOVER_BG}; color: {t.TEXT_PRIMARY};')
    sheet += rule('QPushButton#DsChip:focus', f'border-color: {t.CONTROL_OUTLINE};')
    sheet += rule('QLabel#DsPaletteAxis', f'background: transparent; color: {t.TEXT_SECONDARY};')
    sheet += rule('QCheckBox', f'color: {t.TEXT_PRIMARY}; spacing: {s(6)}px; font-size: {s(t.SIZE_UI)}px;')
    sheet += rule('QCheckBox:focus', f'color: {t.MODEL_ACCENT};')
    sheet += rule('QCheckBox:disabled', f'color: {t.TEXT_DISABLED};')
    sheet += rule('QCheckBox::indicator', f'width: {s(12)}px; height: {s(12)}px; border: 1px solid {t.BORDER_STRONG}; border-radius: {s(3)}px; background: {t.GROUND};')
    sheet += rule('QCheckBox::indicator:checked', f'background: {t.MODEL_ACCENT}; border-color: {t.MODEL_ACCENT}; image: url("{check}");')
    sheet += rule('QCheckBox::indicator:disabled', f'background: {t.DISABLED_BG}; border-color: {t.BORDER};')
    sheet += rule('QTabBar::tab', f'background: {t.GROUND}; color: {t.TEXT_SECONDARY}; padding: {s(7)}px 12px; margin-right: {s(4)}px; border-radius: {s(7)}px; border: 1px solid {t.BORDER};')
    sheet += rule('QTabBar::tab:selected', f'background: {t.MODEL_SELECTION}; color: {t.MODEL_ACCENT}; border-color: {t.CONTROL_OUTLINE};')
    sheet += rule('QTabWidget::pane', 'border: none;')
    sheet += rule('QGroupBox#DsJevRouting', f'border-radius: {s(9)}px; padding: {s(12)}px {s(8)}px {s(8)}px;')
    sheet += f'''
#DsRoot[synapse_submenu="true"][panel_popup="tool"],
#DsModelPicker[synapse_submenu="true"],
#DsRoot[synapse_submenu="true"] QFrame#PaletteContainer {{
    background: {t.PANEL}; border: 1px solid {t.BORDER}; border-radius: {s(10)}px;
}}
#DsModelPicker[synapse_submenu="true"] QListWidget#DsModelList {{
    background: {t.PANEL}; border: none; padding: 0;
}}
QMenu#DsSubmenu {{
    background: {t.PANEL}; color: {t.TEXT_PRIMARY}; border: 1px solid {t.BORDER};
    border-radius: {s(9)}px; padding: {s(6)}px; menu-scrollable: 1;
}}
QMenu#DsSubmenu::item {{ padding: {s(7)}px {s(14)}px; border-radius: {s(6)}px; }}
QMenu#DsSubmenu::item:selected {{ background: {t.HOVER_BG}; color: {t.WARM}; }}
QMenu#DsSubmenu::item:disabled {{ color: {t.TEXT_DISABLED}; }}
QMenu#DsSubmenu::separator {{ background: {t.BORDER}; height: 1px; margin: {s(6)}px {s(8)}px; }}
'''
    return sheet
