//! Shared conversion and word decisions. Host adapters own the UI and focus.
#[cfg(any(target_os = "windows", test))]
mod auto;
#[path = "../src/actions/preview/keyboard.rs"]
mod keyboard;

/// Convert US → Russian in place. Flags select reverse (1), Mac (2) and GB (4).
/// Unmapped code units, including both halves of a surrogate pair, are preserved.
///
/// # Safety
/// For a nonempty buffer, the caller must have exclusive access to one
/// allocation containing at least `count` initialized, writable u16 values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn rya_switch_utf16(text: *mut u16, count: usize, flags: u32) {
    if text.is_null() || count == 0 || !text.is_aligned() || count > isize::MAX as usize / 2 {
        return;
    }
    let map = keyboard::mapper(flags & 1 != 0, flags & 2 != 0, flags & 4 != 0);
    // SAFETY: the caller supplies the initialized, exclusive buffer described above.
    for unit in unsafe { std::slice::from_raw_parts_mut(text, count) } {
        if let Some(ch) = char::from_u32(u32::from(*unit)) {
            // All keys in the shared tables are single BMP scalars.
            *unit = map(ch) as u16;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::keyboard::{GB, RU, RU_MAC, US};
    use super::rya_switch_utf16;

    #[test]
    fn all_keys_in_both_directions() {
        for (en, english) in [(0, US), (4, GB)] {
            for (ru, russian) in [(0, RU), (2, RU_MAC)] {
                assert_eq!(english.chars().count(), russian.chars().count());
                for keys in [english, russian] {
                    assert!(keys.chars().all(|c| c.len_utf16() == 1));
                }
                let mut units: Vec<_> = english.encode_utf16().collect();
                for (direction, expected) in [(0, russian), (1, english)] {
                    // SAFETY: the vector is exclusively borrowed for the call.
                    unsafe {
                        rya_switch_utf16(units.as_mut_ptr(), units.len(), en | ru | direction)
                    };
                    assert_eq!(String::from_utf16(&units).unwrap(), expected);
                }
            }
        }
    }

    #[test]
    fn preserves_surrogates_and_embedded_nuls() {
        let mut units = [0xD800, 'а' as u16, 0xDC00, 0, 'и' as u16];
        // SAFETY: only this buffer is accessed. A zero count needs no allocation.
        unsafe {
            rya_switch_utf16(units.as_mut_ptr(), units.len(), 1);
            rya_switch_utf16(std::ptr::null_mut(), 0, 7);
        }
        assert_eq!(units, [0xD800, 'f' as u16, 0xDC00, 0, 'b' as u16]);
    }
}
