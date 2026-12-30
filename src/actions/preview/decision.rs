//! Layout and word-shape checks shared by the Linux and Windows dictionaries.

fn letter(c: char, english: bool) -> bool {
    if english {
        c.is_ascii_alphabetic()
    } else {
        matches!(c, 'А'..='я' | 'ё' | 'Ё')
    }
}

// en_US lacks some British spellings and borrowed words. For short alphabetic
// inputs, a vowel with no long consonant cluster is enough reason to abstain.
fn plausible_short_english(input: &str) -> bool {
    let vowel = |c: &u8| matches!(c.to_ascii_lowercase(), b'a' | b'e' | b'i' | b'o' | b'u');
    input.len() <= 4
        && input.bytes().all(|c| c.is_ascii_alphabetic())
        && input.as_bytes().windows(3).all(|s| s.iter().any(vowel))
}

// Short Cyrillic forms may be legitimate names, inflections or abbreviations
// even when absent from the source dictionary. Abstain on vowel-bearing
// forms up to four letters. This deliberately sacrifices some recall.
fn plausible_short_russian(input: &str, length: usize) -> bool {
    length <= 4
        && input.chars().all(|c| letter(c, false))
        && input.chars().any(|c| "аеёиоуыэюяАЕЁИОУЫЭЮЯ".contains(c))
}

fn eligible(input: &str, english: bool, trusted_target: bool) -> bool {
    let length = input.chars().count();
    if !(3..=48).contains(&length)
        || input.starts_with(['"', '\'']) && input.ends_with(['"', '\''])
        || !trusted_target && english && plausible_short_english(input)
        || !trusted_target && !english && plausible_short_russian(input, length)
    {
        return false;
    }
    let mut letters = input.chars().filter(|c| c.is_alphabetic());
    if letters.clone().any(|c| !letter(c, english)) || letters.clone().count() < 2 {
        return false;
    }
    // Skip camelCase and short all-caps identifiers. Mixed-case typo correction
    // is an independent setting applied by the caller.
    let first = letters.next().unwrap();
    letters.clone().all(char::is_lowercase)
        || (length > 4 && first.is_uppercase() && letters.all(char::is_uppercase))
}

pub(super) struct Candidate<'a> {
    pub original: &'a str,
    pub trusted: bool,
}

/// Reject mixed scripts, identifiers and weak short words before looking up
/// either dictionary. An explicit target still needs the source-word veto.
pub(super) fn candidate<'a>(
    input: &'a str,
    mapped: &str,
    english: bool,
    learned: bool,
    contextual: bool,
) -> Option<Candidate<'a>> {
    let trusted = learned || technical_term(mapped, english);
    if !eligible(input, english, trusted || contextual)
        || !mapped.chars().all(|c| letter(c, !english))
    {
        return None;
    }
    // A final QWERTY key can be either punctuation or a Russian letter.
    // Always check the source without that punctuation.
    Some(Candidate {
        original: input.trim_end_matches(['.', ',', ':', ';']),
        trusted,
    })
}

// Technical terms missing from the dictionaries or blocked by short-word checks.
// Preserve casing and the source-word veto even for these exact targets.
fn technical_term(word: &str, from_english: bool) -> bool {
    if from_english {
        return matches!(
            word,
            "трей"
                | "Трей"
                | "трея"
                | "Трея"
                | "трее"
                | "Трее"
                | "треем"
                | "Треем"
                | "трею"
                | "Трею"
        );
    }
    ["opencode", "deepseek", "rust"]
        .iter()
        .any(|name| word.eq_ignore_ascii_case(name))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn short_russian_word_shapes_do_not_need_a_dictionary_hit() {
        for word in ["сфе", "Чай", "Брют", "Ёжик", "фью"] {
            assert!(!eligible(word, false, false));
        }
        for word in ["вщп", "руддщ"] {
            assert!(eligible(word, false, false));
        }
    }
}
