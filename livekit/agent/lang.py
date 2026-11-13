"""
Which language should the reply be in? Decided from the transcript of the question, so
it doesn't depend on the voice model's guess (which drifts with the conversation and with
accents). Returns None when there isn't enough to go on; the model then decides.

Note: OpenAI's transcriber writes spoken Urdu in Urdu, Hindi (Devanagari) or Latin script
depending on the audio, so script alone isn't the language: Devanagari is treated as
Urdu/Hindi speech (answered in Urdu), and Latin text is split into English vs Roman Urdu
by common words.
"""
import re

_PASHTO = set("ټډړږښګڼۍېځڅ")
_SINDHI = set("ڄڃڏڙڪڻڱڳڀٺٽڦڇ")
_ROMAN_URDU = {"hai", "hain", "kya", "kia", "yeh", "ye", "woh", "wo", "mein", "main", "ka", "ki",
               "ke", "ko", "se", "aur", "nahi", "nahin", "batao", "bataein", "kitne", "kitna",
               "kaun", "kaunsi", "kahan", "kaise", "ap", "aap", "tum", "iska", "iski", "is",
               "us", "ho", "hoon", "tha", "thi", "dobara", "phir", "acha", "haan", "ji", "par"}
_ENGLISH = {"the", "what", "is", "are", "this", "that", "how", "many", "much", "which", "where",
            "who", "can", "you", "tell", "me", "read", "it", "of", "in", "on", "my", "a", "an",
            "please", "does", "do", "say", "written", "there", "time", "date"}


def reply_language(text: str, assistant_name: str = "Jarvis") -> str | None:
    text = re.sub(re.escape(assistant_name), " ", text, flags=re.IGNORECASE)
    letters = [c for c in text if c.isalpha()]
    script_letters = sum("\u0600" <= c <= "\u06FF" or "\u0900" <= c <= "\u097F" for c in letters)
    if len(letters) < 4 and not (script_letters >= 2 and script_letters * 2 > len(letters)):
        return None
    if any(c in _PASHTO for c in text):
        return "Pashto"
    if any(c in _SINDHI for c in text):
        return "Sindhi"
    if any("਀" <= c <= "੿" for c in text):
        return "Punjabi"
    arabic = sum("؀" <= c <= "ۿ" for c in letters)
    deva = sum("ऀ" <= c <= "ॿ" for c in letters)
    latin = sum(c.isascii() for c in letters)
    if arabic + deva > latin:
        return "Urdu"
    words = re.findall(r"[a-z']+", text.lower())
    if len(words) < 2:
        return None
    en = sum(w in _ENGLISH for w in words)
    ur = sum(w in _ROMAN_URDU for w in words)
    if en > ur:
        return "English"
    if ur > en:
        return "Urdu"
    return None
