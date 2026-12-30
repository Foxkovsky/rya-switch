use crate::config::{Config, valid_site};
use std::fmt::Write;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

/// This is the entire text to show before confirmation and to send on acceptance.
pub fn search_text(query: &str, site: &str) -> Result<String, String> {
    if query.trim().is_empty() {
        return Err("Введите запрос.".into());
    }
    if query.len() > 4096 || query.chars().any(char::is_control) {
        return Err("Нужна одна строка до 4096 байт без управляющих символов.".into());
    }
    if !valid_site(site) {
        return Err("Укажите домен сайта без схемы, пути и параметров.".into());
    }
    Ok(if site.is_empty() {
        query.to_owned()
    } else {
        format!("site:{site} {query}")
    })
}

/// Derive suggestions from the current field only. Never persist search history.
pub fn suggestions(query: &str) -> Vec<String> {
    let query = query.trim();
    if search_text(query, "").is_err() {
        return vec![];
    }
    ["документация", "примеры", "справка"]
        .into_iter()
        .filter(|tail| !query.ends_with(tail))
        .map(|tail| format!("{query} {tail}"))
        .filter(|q| q.len() <= 4096)
        .collect()
}

/// Call only when the user explicitly confirms this exact query.
pub fn search(cfg: &Config, query: &str, site: &str) -> Result<String, String> {
    send(cfg.get("search-engine"), query, site, open)
}

fn send(
    engine: &str,
    query: &str,
    site: &str,
    receiver: impl FnOnce(&str) -> Result<String, String>,
) -> Result<String, String> {
    let text = search_text(query, site)?;
    let mut url = match engine {
        "yandex" => String::from("https://yandex.ru/search/?text="),
        "translate" => String::from("https://translate.yandex.ru/?text="),
        "market" => String::from("https://market.yandex.ru/search?text="),
        "maps" => String::from("https://yandex.ru/maps/?text="),
        "images" => String::from("https://yandex.ru/images/search?text="),
        "wikipedia-ru" => String::from("https://ru.wikipedia.org/w/index.php?search="),
        "wikipedia-en" => String::from("https://en.wikipedia.org/w/index.php?search="),
        "duckduckgo" => String::from("https://duckduckgo.com/?q="),
        _ => return Err("Неизвестная поисковая система.".into()),
    };
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || b"-_.~".contains(&byte) {
            url.push(char::from(byte));
        } else {
            write!(url, "%{byte:02X}").expect("writing to a String");
        }
    }
    receiver(&url)
}

fn open(url: &str) -> Result<String, String> {
    dispatch(
        Command::new("xdg-open").arg(url),
        "Запрос передан браузеру.",
        "Не удалось запустить xdg-open. Проверьте браузер по умолчанию.",
        "Не удалось открыть поиск. Проверьте браузер по умолчанию.",
    )
}

pub(super) fn dispatch(
    cmd: &mut Command,
    success: &str,
    missing: &str,
    failure: &str,
) -> Result<String, String> {
    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| missing)?;
    // A mail client or browser may run for the whole session. Never kill it
    // or retry the request when its launcher outlives the feedback window.
    let deadline = Instant::now() + Duration::from_secs(2);
    loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success() => return Ok(success.into()),
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(20)),
            Ok(None) => {
                reap_later(child);
                return Ok("Обработчик запущен. Результат пока не подтверждён.".into());
            }
            _ => return Err(failure.into()),
        }
    }
}

// One waiter for all slow desktop handlers. The last exit and the next
// insertion are serialized, so an idle session keeps no polling thread.
fn reap_later(child: Child) {
    static HANDLERS: Mutex<Vec<Child>> = Mutex::new(Vec::new());
    let mut list = HANDLERS.lock().unwrap();
    list.push(child);
    if list.len() == 1 {
        thread::spawn(|| {
            loop {
                thread::sleep(Duration::from_millis(250));
                let mut list = HANDLERS.lock().unwrap();
                list.retain_mut(|child| matches!(child.try_wait(), Ok(None)));
                if list.is_empty() {
                    break;
                }
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_a_confirmed_query_reaches_the_receiver() {
        let mut received = Vec::new();
        let mut receiver = |url: &str| {
            received.push(url.to_owned());
            Ok(String::new())
        };
        let shown = search_text("тест & 1", "example.org").unwrap();
        assert_eq!(shown, "site:example.org тест & 1");
        assert!(!suggestions("тест").is_empty());
        for (engine, query, site) in [
            ("yandex", " ", ""),
            ("yandex", "a\nb", ""),
            ("duckduckgo", "ok", "x.org/#"),
            ("unknown", "ok", ""),
            ("yandex", "ok", "https://example.org"),
        ] {
            assert!(send(engine, query, site, &mut receiver).is_err());
        }
        send("yandex", "тест & 1", "example.org", receiver).unwrap();
        assert_eq!(
            received,
            [
                "https://yandex.ru/search/?text=site%3Aexample.org%20%D1%82%D0%B5%D1%81%D1%82%20%26%201"
            ]
        );
    }

    #[test]
    fn selected_destinations_receive_only_the_encoded_query() {
        for (id, domain) in [
            ("translate", "translate.yandex.ru"),
            ("maps", "yandex.ru"),
            ("market", "market.yandex.ru"),
            ("images", "yandex.ru"),
            ("wikipedia-ru", "ru.wikipedia.org"),
            ("wikipedia-en", "en.wikipedia.org"),
        ] {
            send(id, "тест & 1", "", |url| {
                assert!(url.starts_with(&format!("https://{domain}/")));
                assert!(url.ends_with("=%D1%82%D0%B5%D1%81%D1%82%20%26%201"));
                Ok(String::new())
            })
            .unwrap();
        }
    }
    #[test]
    fn preserves_literal_query_and_reports_open_failure() {
        let query = String::from(" +?#%&q=b ");
        let result = send("duckduckgo", &query, "", |url| {
            assert_eq!(url, "https://duckduckgo.com/?q=%20%2B%3F%23%25%26q%3Db%20");
            Err("обработчик недоступен".into())
        });
        assert!(result.is_err());
        assert_eq!(query, " +?#%&q=b ");
        assert!(suggestions(" ").is_empty());
    }
}
