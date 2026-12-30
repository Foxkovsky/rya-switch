//! Conservative RU ↔ EN decision, independent of manual conversion and user rules.
use std::cell::RefCell;
use std::ffi::{CStr, CString, c_char, c_int, c_void};
use std::path::Path;
use std::ptr::NonNull;

#[link(name = "libhunspell-1.7.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn Hunspell_create(aff: *const c_char, dic: *const c_char) -> *mut c_void;
    fn Hunspell_destroy(handle: *mut c_void);
    fn Hunspell_spell(handle: *mut c_void, word: *const c_char) -> c_int;
    fn Hunspell_get_dic_encoding(handle: *mut c_void) -> *const c_char;
}

struct Dictionary(NonNull<c_void>);

impl Dictionary {
    fn open(locale: &str) -> Option<Self> {
        let file = |suffix: &str| {
            let path = format!("/usr/share/hunspell/{locale}.{suffix}");
            if !Path::new(&path).is_file() {
                return None;
            }
            CString::new(path).ok()
        };
        let (aff, dic) = (file("aff")?, file("dic")?);
        // SAFETY: both paths are NUL-terminated for the duration of the call.
        // The returned handle is owned here and released exactly once in Drop.
        let handle = Self(NonNull::new(unsafe {
            Hunspell_create(aff.as_ptr(), dic.as_ptr())
        })?);
        // SAFETY: the encoding string belongs to the live dictionary.
        let encoding = unsafe { Hunspell_get_dic_encoding(handle.0.as_ptr()) };
        if encoding.is_null()
            || !unsafe { CStr::from_ptr(encoding) }
                .to_bytes()
                .eq_ignore_ascii_case(b"UTF-8")
        {
            return None;
        }
        Some(handle)
    }

    fn accepts(&mut self, word: &str) -> bool {
        let Ok(word) = CString::new(word) else {
            return false;
        };
        // SAFETY: the handle is exclusively borrowed, the string is valid for this call.
        unsafe { Hunspell_spell(self.0.as_ptr(), word.as_ptr()) > 0 }
    }
}

impl Drop for Dictionary {
    fn drop(&mut self) {
        // SAFETY: this is the unique owner of a successful Hunspell_create result.
        unsafe { Hunspell_destroy(self.0.as_ptr()) }
    }
}

struct Dictionaries {
    en: Dictionary,
    ru: Dictionary,
}

impl Dictionaries {
    fn load() -> Option<Self> {
        Some(Self {
            en: Dictionary::open("en_US")?,
            ru: Dictionary::open("ru_RU")?,
        })
    }
}

thread_local! {
    // Hunspell handles are mutable, never shared across editor threads.
    static DICTIONARIES: RefCell<Option<Dictionaries>> = RefCell::new(Dictionaries::load());
}

pub(super) fn warm_up() {
    DICTIONARIES.with(|_| ());
}

pub(super) fn known_russian(word: &str) -> bool {
    DICTIONARIES.with_borrow_mut(|pair| pair.as_mut().is_some_and(|p| p.ru.accepts(word)))
}

#[path = "decision.rs"]
mod decision;

/// Prefer a valid original, including inflected forms and proper nouns. If one
/// dictionary is missing we cannot establish that the source is unknown.
pub(super) fn accepts(cfg: &super::Config, input: &str, mapped: &str, source: &str) -> bool {
    check(cfg, input, mapped, source, false)
}

pub(super) fn accepts_in_phrase(cfg: &super::Config, input: &str, mapped: &str) -> bool {
    check(cfg, input, mapped, "EN", true)
}

fn check(cfg: &super::Config, input: &str, mapped: &str, source: &str, contextual: bool) -> bool {
    let english = source == "EN";
    let Some(choice) = decision::candidate(input, mapped, english, cfg.learned(mapped), contextual)
    else {
        return false;
    };
    DICTIONARIES.with_borrow_mut(|pair| {
        let Some(pair) = pair else { return false };
        let (from, to) = if english {
            (&mut pair.en, &mut pair.ru)
        } else {
            (&mut pair.ru, &mut pair.en)
        };
        // Hunspell's uppercase lookup covers lower-case forms, names and abbreviations.
        !cfg.learned(choice.original)
            && !from.accepts(choice.original)
            && !from.accepts(&choice.original.to_uppercase())
            && (choice.trusted || to.accepts(mapped))
    })
}
