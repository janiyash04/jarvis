"""
Online learning -- 2026-07-11 ("see if jarvis can learn new things online").

Jarvis could already READ the web (webtools.py) and REMEMBER things
(memory.py), but those were two separate acts: research produced a one-off
brief that vanished on restart, and memory only held what the user explicitly
dictated. This closes the loop into genuine learning: Jarvis researches a
topic on the live web, distills it into a handful of durable, standalone
facts, and writes each one into its persistent memory so it actually KNOWS
them in every future session -- not just for the rest of this conversation.

It reuses webtools' search/fetch helpers (no duplicate HTTP logic) and
memory.remember_fact for storage (same SQLite store recall_facts reads from),
so anything learned here surfaces later through the normal "recall what you
know" path the system prompt already leans on.
"""

import config
import dashboard_bridge
import memory
import webtools
import voice

# Learned facts are tagged so they're distinguishable from things the user
# told Jarvis directly -- useful if you ever want to audit or trust-weight
# them, and honest about provenance ("you learned that online" vs "I told
# you that").
_LEARNED_PREFIX = "[learned online] "


def _distill_facts(topic: str, source_text: str) -> list[str]:
    """Asks the model to boil the gathered material down to a few short,
    self-contained factual statements suitable for long-term storage.
    Returns a list of plain sentences (never raises -- returns [] on any
    failure so learn_online can report a clean partial result)."""
    prompt = (
        f"You are building durable memory about the topic: {topic}.\n"
        "From the source material below, extract 3 to 6 of the most important, "
        "accurate, self-contained facts worth remembering long-term. Rules:\n"
        "- Each fact must stand on its own without the topic as context "
        "(include the subject in the sentence).\n"
        "- One fact per line, plain sentences, no numbering, no bullet "
        "characters, no markdown.\n"
        "- Prefer stable, general facts over ephemeral details.\n"
        "- If the sources genuinely contain nothing worth remembering, return "
        "nothing.\n\nSOURCE MATERIAL:\n" + source_text
    )
    try:
        from google import genai
        import genai_factory
        client = genai_factory.make_client(60.0)
        try:
            response = client.models.generate_content(
                model=config.GEMINI_STRONG_MODEL, contents=prompt
            )
        except Exception:
            response = client.models.generate_content(
                model="gemini-3.1-flash-lite", contents=prompt
            )
        raw = (response.text or "").strip()
    except Exception:
        return []

    facts = []
    for line in raw.splitlines():
        line = line.strip()
        # defensive cleanup in case the model still emits a bullet/number
        line = line.lstrip("-•*0123456789. )").strip()
        if len(line) > 12:  # skip stray fragments / empty lines
            facts.append(line)
    return facts[:6]


def learn_online(topic: str) -> str:
    """Researches a topic on the live web and permanently learns it: reads
    several sources, distills the key facts, and saves them to long-term
    memory so Jarvis still knows them in future sessions. Use this when the
    user asks you to LEARN or STUDY something, to "read up on" / "get up to
    speed on" / "remember what you find about" a subject, or any time they
    want knowledge to stick rather than just a one-off answer (for a
    throwaway answer with no need to remember it, use research_topic or
    search_web instead).

    Args:
        topic: What to go and learn about, e.g. "how mRNA vaccines work" or
            "the rules of cricket".
    """
    if not voice.confirm(
        f"Research '{topic}' online and save distilled facts to durable memory?"
    ):
        return "Online learning was not confirmed, so I didn't research or save anything."

    try:
        sources = webtools._search_urls(topic, limit=4)
    except Exception as e:
        return f"I couldn't reach the web to start learning about that ({e})."
    if not sources:
        return "The web search came back empty, so there was nothing for me to learn -- try rewording the topic."

    collected = []
    for title, url in sources:
        if len(collected) >= 3:
            break
        text = webtools.read_webpage(url)
        # read_webpage returns an error string on failure -- skip those.
        if text and not text.startswith("Couldn't fetch") and len(text) > 300:
            collected.append(f"SOURCE: {title} ({url})\n{text[:2500]}")
    if not collected:
        return "I found some pages but couldn't read them well enough to learn anything reliable. Try a different topic or source."

    facts = _distill_facts(topic, "\n\n".join(collected))
    if not facts:
        return f"I read up on {topic}, but didn't find anything solid enough to commit to memory."

    saved = []
    for fact in facts:
        try:
            memory.remember_fact(_LEARNED_PREFIX + fact)
            saved.append(fact)
        except Exception:
            continue

    if not saved:
        return f"I learned about {topic}, but couldn't save it to memory just now."

    readout = "\n".join(f"• {f}" for f in saved)
    dashboard_bridge.show_text_stage(f"Learned: {topic}", "MEMORY", readout)
    spoken_count = len(saved)
    lead = saved[0]
    return (
        f"I've read up on {topic} and committed {spoken_count} "
        f"{'fact' if spoken_count == 1 else 'facts'} to memory. "
        f"For instance: {lead} It'll stick from now on."
    )
