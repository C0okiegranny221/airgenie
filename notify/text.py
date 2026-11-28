"""The end-of-call summary as a short chat message. One builder, three renderings: plain text (shown on the
site), WhatsApp markup (*bold* / _italic_) and Telegram HTML (<b> / <i>, with the content escaped)."""
import html

MAX_CHARS = 1500


def format_summary(summary: dict, style: str = "plain") -> str:
    if style == "html":
        esc, b, i = html.escape, (lambda s: f"<b>{s}</b>"), (lambda s: f"<i>{s}</i>")
    elif style == "whatsapp":
        esc, b, i = (lambda s: s), (lambda s: f"*{s}*"), (lambda s: f"_{s}_")
    else:
        esc, b, i = (lambda s: s), (lambda s: s), (lambda s: s)
    when = summary["started_at"].replace("T", " ")[:16]
    lines = [f"✈️ {b('AirGenie call summary')}  ({when}, {summary['turns']} turns)", "",
             esc(summary["narrative_summary"].strip())]
    if summary.get("qa"):
        lines += ["", b("What was asked")]
        lines += [f"• {esc(qa['question'])} → {esc(qa['answer_given'])}" for qa in summary["qa"][:4]]
    if summary.get("unresolved"):
        lines += ["", b("Unresolved")] + [f"• {esc(u)}" for u in summary["unresolved"][:3]]
    if summary.get("follow_up_actions"):
        lines += ["", b("Next steps")] + [f"• {esc(a)}" for a in summary["follow_up_actions"][:3]]
    if h := summary.get("handoff"):
        lines += ["", f"📞 Handed to the support team: {esc(h)}"]
    lines += ["", f"Escalation: {'recommended' if summary.get('escalation_recommended') else 'not needed'} · "
                  f"Sentiment: {esc(str(summary.get('caller_sentiment', '-')))}",
              i("Independent demo on public policy documents; not affiliated with IndiGo.")]
    text = "\n".join(lines)
    if len(text) <= MAX_CHARS:
        return text
    # Trim the narrative rather than cutting through markup at the end.
    over = len(text) - MAX_CHARS + 1
    short = summary["narrative_summary"].strip()[: max(80, len(summary["narrative_summary"]) - over)].rstrip() + "…"
    return format_summary({**summary, "narrative_summary": short, "qa": summary.get("qa", [])[:2]}, style)
