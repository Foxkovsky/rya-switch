//! A prefix has no delimiter yet. Leave short, pronounceable and mixed
//! fragments to the normal word-boundary decision, even if a rule matches.
use crate::config::Config;

pub fn early(cfg: &Config, text: &str, layout: &str) -> Option<(String, String)> {
    if !cfg.enabled("auto")
        || !(6..=48).contains(&text.chars().count())
        || !text.chars().all(|c| match layout {
            "EN" => c.is_ascii_lowercase() && !"aeiouy".contains(c),
            "RU" => ('а'..='я').contains(&c) && !"аеиоуыэюя".contains(c),
            _ => false,
        })
        || cfg.rule(text).is_some()
        || super::expansion(cfg, text, layout)
    {
        return None;
    }
    // The usual dictionary check still has to reject the original and
    // accept the mapped word. Case-only edits never switch the layout.
    let (word, next) = super::preview(cfg, text, layout, false);
    (next != layout && word != text).then_some((word, next))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_speculative_conversion_of_short_words_identifiers_or_expansions() {
        let mut cfg = Config::default();
        for word in [
            "her", "ghbdt", "ghbdtn2", "Ghbdtn", "GhBDtN", "ghbdtn.", "layout",
        ] {
            assert!(early(&cfg, word, "EN").is_none());
        }
        for word in ["рук", "руддщ", "ghbdtn"] {
            assert!(early(&cfg, word, "RU").is_none());
        }
        cfg.options.insert("expand".into(), "true".into());
        cfg.lists.insert(
            "expansions".into(),
            [("ghbdtn".into(), "test".into())].into(),
        );
        assert!(early(&cfg, "ghbdtn", "EN").is_none());
        cfg.lists.clear();
        cfg.lists
            .insert("rules".into(), [("ghbdtn".into(), "keep".into())].into());
        assert!(early(&cfg, "ghbdtn", "EN").is_none());
        cfg.lists.clear();
        cfg.options.insert("auto".into(), "false".into());
        assert!(early(&cfg, "ghbdtn", "EN").is_none());
    }
}
