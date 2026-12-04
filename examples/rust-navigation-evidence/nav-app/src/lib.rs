use nav_adapter::Selected as Current;
use nav_core::dispatch;

pub fn output() -> (&'static str, &'static str) {
    ("索引😀", dispatch(&Current))
}
