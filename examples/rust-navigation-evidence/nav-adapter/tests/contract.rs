use nav_adapter::Basic;
use nav_core::Render;

#[test]
fn dispatch_contract() {
    assert_eq!(Basic.render(), "basic");
}
