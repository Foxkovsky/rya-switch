//! Explicit actions only. This module never monitors the keyboard or reads a selection.
mod early;
mod preview;
mod search;
mod share;
mod updates;

pub use early::early;
pub use preview::{CURSOR, expansion, expansion_cursor, preview, template, warm_up};
pub(crate) use preview::{
    MARKS, leading_pair, paired_quotes, preview_with_context, recent_scripts, wait_for_more,
};
pub use search::{search, search_text, suggestions};
pub use share::{draft, valid_link};
pub use updates::updates;
