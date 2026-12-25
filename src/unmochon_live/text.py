import re
import unicodedata

STOP = set("কি কী কত কিভাবে কীভাবে করতে করার পেতে পাবো হবে আছে জন্য আমি আমার আমাকে এর এবং বা the a an is are how what to for of do get need required requirements documents new".split())

def normalize(text):
    return unicodedata.normalize("NFC", text.lower()).replace("বয়", "বয়")

def tokens(text):
    words = re.findall(r"[a-z0-9]+|[\u0980-\u09ff]+", normalize(text))
    words = [w for w in words if w not in STOP and len(w) > 1]
    aliases = {"ভাতার": "ভাতা", "বয়সের": "বয়স", "বয়স": "বয়স", "age": "বয়স",
               "elderly": "বয়স্ক", "allowance": "ভাতা", "old": "বয়স্ক", "বৃদ্ধ": "বয়স্ক"}
    return [aliases.get(w, w) for w in words]

def freshness_requested(q):
    q = normalize(q)
    return any(w in q for w in ("latest", "current", "today", "updated", "নতুন নিয়ম", "সর্বশেষ", "বর্তমান", "এখন", "আজ"))


# ---------------------------------------------------------------- Banglish (Bangla in Latin letters)
BANGLISH_WORDS = set("""ami amar amake amra apni apnar ki kivabe kibhabe kemne kemon kothay kokhon kobe keno koto kara
kar kader korbo korte kori kora korar pabo pete pai paoya paowa pawa jonno theke hobe hoy hoi ache achhe nai nei lagbe
dorkar sorkar sarkari sorkari vata bhata jomi khajna khatian namjari dag jonmo nibondhon mrittu janmo
krishok krishi durjog tran sahajjo shahajjo bonna ghurnijhor bidhoba boyosko protibondhi niyom nium kagoj kagojpotro
taka dam abedon aabedon kon koyta koiti dibo dite deya lage pele prokolp prokolpo ovijog obhijog
shohayota sohayota prodona jela zila upojela mousum sar bij fosol""".split())
_SUFFIXES = ("gulo", "der", "er", "te", "ke", "r", "e")


def _banglish_word(w):
    """In the list, or an inflected form of a listed word (jomir -> jomi, prokolper -> prokolp)."""
    return w in BANGLISH_WORDS or any(w.endswith(x) and w[: -len(x)] in BANGLISH_WORDS for x in _SUFFIXES)


def is_banglish(text):
    """Latin-script text with at least two common romanised Bangla words (English rarely has them)."""
    words = re.findall(r"[a-z]+", text.lower())
    if not words or re.search(r"[ঀ-৿]", text):
        return False
    return sum(_banglish_word(w) for w in words) >= 2


def banglish_to_bangla(text, timeout=20):
    """Rewrite a Banglish question in Bangla script with the local Ollama model, so the normal
    Bangla search can handle it. Returns the input unchanged if it is not Banglish or Ollama fails."""
    if not is_banglish(text):
        return text
    import os
    import httpx
    prompt = ("Rewrite this Bangla sentence, which is typed in English letters (Banglish), in Bangla script. "
              "Keep the meaning and the words; do not answer it or add anything. Output only the Bangla sentence.\n\n"
              + text)
    try:
        r = httpx.post(os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/generate", timeout=timeout,
                       json={"model": os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct"), "prompt": prompt,
                             "stream": False, "options": {"temperature": 0, "num_predict": 120}})
        out = (r.json().get("response") or "").strip().strip('"').splitlines()[0].strip()
    except Exception:  # noqa: BLE001  (Ollama not running: search the original text)
        return text
    return out if len(re.findall(r"[ঀ-৿]", out)) >= 3 else text
