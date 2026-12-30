"""Exhaustive decision audit of installed Hunspell entries, without UI or user data."""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager, ExitStack
import ctypes as C
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile


ROOT = Path("/usr/share/hunspell")
LOCALES = {"en_US": "EN", "ru_RU": "RU"}
ALPHABET = {"EN": re.compile("[a-zA-Z]+"), "RU": re.compile("[а-яА-ЯёЁ]+")}
# Positions on US and Russian keyboards. Independent of the binary's converter.
ROWS = [
    ("`1234567890-=", "ё1234567890-="),
    ("~!@#$%^&*()_+", "Ё!\"№;%:?*()_+"),
    ("qwertyuiop[]\\", "йцукенгшщзхъ\\"),
    ("QWERTYUIOP{}|", "ЙЦУКЕНГШЩЗХЪ/"),
    ("asdfghjkl;'", "фывапролджэ"),
    ('ASDFGHJKL:"', "ФЫВАПРОЛДЖЭ"),
    ("zxcvbnm,./", "ячсмитьбю."),
    ("ZXCVBNM<>?", "ЯЧСМИТЬБЮ,"),
]


def load_words(locale):
    lines = (ROOT / f"{locale}.dic").read_text(encoding="utf-8-sig").splitlines()
    words = {}
    counts = Counter(declared=int(lines[0]), rows=len(lines) - 1, blank=0, flagged=0, duplicates=0)
    for row in lines[1:]:
        if not row.strip():
            counts["blank"] += 1
            continue
        # Flags describe inflections. Do not generate them or count homonyms twice.
        columns = re.split(r"(?<!\\)/", row.split()[0], maxsplit=1)
        word = columns[0].replace(r"\/", "/")
        counts["flagged"] += len(columns) == 2
        if not word:
            raise ValueError("Empty dictionary headword")
        counts["duplicates"] += word in words
        words[word] = None
    counts["unique"] = len(words)
    return list(words), counts


@contextmanager
def dictionary(locale):
    # Distinguish genuine ambiguities, including inflected forms, from misses.
    lib = C.CDLL("libhunspell-1.7.so.0")
    lib.Hunspell_create.argtypes = [C.c_char_p, C.c_char_p]
    lib.Hunspell_create.restype = C.c_void_p
    lib.Hunspell_spell.argtypes = [C.c_void_p, C.c_char_p]
    lib.Hunspell_spell.restype = C.c_int
    lib.Hunspell_destroy.argtypes = [C.c_void_p]
    lib.Hunspell_destroy.restype = None
    handle = lib.Hunspell_create(*(bytes(ROOT / f"{locale}.{ext}") for ext in ("aff", "dic")))
    if not handle:
        raise RuntimeError(f"Cannot load {locale}")
    try:
        yield lambda text: lib.Hunspell_spell(handle, text.encode("utf-8")) > 0
    finally:
        lib.Hunspell_destroy(handle)


def audit(binary, locale, profile):
    env = {"HOME": profile, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
           "TMPDIR": profile, "XDG_CONFIG_HOME": profile, "XDG_DATA_HOME": profile,
           "XDG_CACHE_HOME": profile, "XDG_STATE_HOME": profile, "XDG_RUNTIME_DIR": profile}

    def cli(*args, data=""):
        return subprocess.run([binary, *args], input=data, capture_output=True, check=True,
                              cwd=profile, env=env, encoding="utf-8", timeout=120).stdout

    options = {k: cli("get", k).strip() for k in ("auto", "learning", "layout-en", "layout-ru")}
    if options != {"auto": "true", "learning": "false", "layout-en": "us", "layout-ru": "ru"}:
        raise RuntimeError("Unexpected default settings")
    words, inventory = load_words(locale)
    other = next(key for key in LOCALES if key != locale)
    target, wrong = LOCALES[locale], LOCALES[other]
    pairs = [(a, b) for us, ru in ROWS for a, b in zip(us, ru, strict=True)]
    mapping = dict(pairs if target == "EN" else [(b, a) for a, b in pairs])
    groups = defaultdict(lambda: Counter(words=0, preserved=0, false_layout=0, changed_text_only=0,
                                         tested_wrong=0, corrected=0, missed=0, incorrect=0))
    examples = defaultdict(list)

    def record(kind, word, typed, result):
        if len(examples[kind]) < 3:
            examples[kind].append({"word": word, "typed": typed, "text": result["text"].rstrip(),
                                   "layout": result["layout"]})

    with ExitStack() as stack:
        known_target = stack.enter_context(dictionary(locale))
        known_source = stack.enter_context(dictionary(other))
        for start in range(0, len(words), 16384):
            batch, cases = [], []
            for word in words[start:start + 16384]:
                regular = bool(ALPHABET[target].fullmatch(word))
                tags = ["all", "alphabetic" if regular else "special"]
                mapped = "".join(mapping[ch] for ch in word) if all(ch in mapping for ch in word) else None
                if mapped is None or mapped == word:
                    tags.append("unmappable" if mapped is None else "identical")
                    mapped = None
                elif regular:
                    tags.append("length_1_2" if len(word) < 3 else "length_3_4" if len(word) <= 4 else "length_5_plus")
                    tags.append("letter_keys" if mapped.isalpha() else "punctuation_keys")
                    source = mapped.rstrip(".,:;")
                    if not known_target(word):
                        tags.append("target_not_standalone")
                    elif known_source(source) or known_source(source.upper()):
                        tags.append("source_recognized")
                    else:
                        tags.append("target_only")
                for tag in tags:
                    groups[tag]["words"] += 1
                for text, layout in ((word, target), (mapped, wrong)):
                    if text is not None:
                        batch.append(json.dumps(dict(id=str(len(cases)), layout=layout,
                                                     prefix="", typed=text + " "), ensure_ascii=False))
                        cases.append((word, text, layout, tags))
            answers = cli("decide", "--batch", data="\n".join(batch) + "\n").splitlines()
            for index, (case, line) in enumerate(zip(cases, answers, strict=True)):
                word, text, layout, tags = case
                result = json.loads(line)
                actual = result["text"], result["layout"]
                changed = actual != (text + " ", layout)
                if result["id"] != str(index) or result["intervened"] != changed:
                    raise ValueError("Out-of-order or inconsistent decision")
                if layout == target:
                    key = "preserved" if not changed else (
                        "false_layout" if actual[1] != target else "changed_text_only")
                else:
                    key = "corrected" if actual == (word + " ", target) else (
                        "incorrect" if changed else "missed")
                for tag in tags:
                    groups[tag][key] += 1
                    groups[tag]["tested_wrong"] += layout != target
                if key in ("incorrect", "changed_text_only", "false_layout"):
                    record(key, word, text, result)
                elif key == "missed" and "alphabetic" in tags:
                    record("missed_" + tags[-1], word, text, result)

    return {"scope": "Hunspell .dic headwords, not generated inflections or IBus events",
            "locale": locale, "version": cli("--version").strip(), "options": options,
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "dictionary_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                  for loc in LOCALES for ext in ("aff", "dic")
                                  for p in [ROOT / f"{loc}.{ext}"]},
            "inventory": inventory, "groups": groups, "examples": examples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--lang", choices=LOCALES, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="dictionary-", dir=args.out.parent.resolve()) as profile:
        report = audit(args.binary.resolve(strict=True), args.lang, profile)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2, sort_keys=True)
        file.write("\n")
    print(args.lang, "decide --batch", report["version"])
    print(json.dumps(report["inventory"]))
    for name in ("all", "alphabetic", "punctuation_keys", "source_recognized", "special"):
        if name in report["groups"]:
            print(name, json.dumps(report["groups"][name]))


if __name__ == "__main__":
    main()
