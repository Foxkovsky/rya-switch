//! Share only a manually selected landing page. Never derive it from a git
//! remote, the current profile, a query, the clipboard or editor contents.
use crate::config::valid_site;
use std::process::Command;

// Syntactic guard, not a network probe. The user must confirm public access.
pub fn valid_link(link: &str) -> bool {
    let Some(host) = link
        .strip_prefix("https://")
        .and_then(|s| s.strip_suffix("/layout-switcher"))
    else {
        return false;
    };
    let Some((_, suffix)) = host.rsplit_once('.') else {
        return false;
    };
    host.len() <= 96
        && host.is_ascii()
        && valid_site(host)
        && host == host.to_ascii_lowercase()
        && suffix.len() >= 2
        && suffix.bytes().all(|b| b.is_ascii_lowercase())
        && !matches!(
            suffix,
            "local"
                | "localhost"
                | "localdomain"
                | "internal"
                | "test"
                | "invalid"
                | "lan"
                | "home"
                | "arpa"
                | "onion"
                | "example"
        )
        && host != "github.com"
        && !host.ends_with(".github.com")
}

pub fn draft(link: &str) -> Result<String, String> {
    if !valid_link(link) {
        return Err("Нужна публичная страница приложения.".into());
    }
    super::search::dispatch(
        Command::new("xdg-email").args(["--subject", "Layout Switcher", "--body", link]),
        "Ссылка передана почтовой программе. Выберите получателя в ней.",
        "Не удалось запустить xdg-email. Проверьте настройки почты.",
        "Не удалось открыть черновик. Проверьте почтовую программу.",
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_plain_https_landing_page_can_reach_the_composer() {
        assert!(valid_link("https://example.org/layout-switcher"));
        for host in [
            "localhost",
            "localhost.localdomain",
            "host.local",
            "127.0.0.1",
            "user@example.org",
            "example.org:443",
            "example.org/secret",
            "github.com",
            "www.github.com",
            "github.com/private",
            "ftp://example.org",
            "example.org?",
            "example.org#fragment",
            "example.org%2f",
            "example.org\n",
            "exаmple.org",
        ] {
            assert!(!valid_link(&format!("https://{host}/layout-switcher")));
        }
        for link in [
            "",
            "http://example.org/layout-switcher",
            "https://example.org",
            "https://example.org/layout-switcher?q=private",
            "https://example.org/layout-switcher#token",
        ] {
            assert!(!valid_link(link));
        }
    }
}
