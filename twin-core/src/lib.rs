pub mod animator;
pub mod timeline;

pub use animator::{Animator, Mode, OUTPUT_COUNT};
pub use timeline::{
    arkit_index, viseme_index, ExpressionTimeline, ARKIT_COUNT, ARKIT_NAMES, VISEME_COUNT,
    VISEME_NAMES,
};
