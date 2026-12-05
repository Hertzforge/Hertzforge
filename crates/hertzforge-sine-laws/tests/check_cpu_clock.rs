//! The Sine check times a law's calls on the calling thread's CPU time, not
//! the wall clock: a law is charged for its own work, and not for the time the
//! host spent elsewhere while the check's thread waited (decided by Kevin,
//! 2026-12-04, after good laws failed the check on a busy host). The fixture
//! stands in for a busy host with a law whose every call waits 4 ms without
//! working, over the 2.5 ms budget on the wall clock; a law that works for its
//! time is still charged (`hertzforge-sine` `law` unit tests).

mod common;

use common::station_for;
use hertzforge_sine::law::servo_blend::{ServoBlendFactory, ServoBlendParams};
use hertzforge_sine::law::{
    LawDescriptor, LawFault, LawValues, SineControlLaw, SineLawFactory, SineLawSetup, TickInputs,
    TickOutputs,
};
use hertzforge_sine_laws::{run_check_case, SineCaseEnd, SineCheckCase};
use std::sync::Arc;
use std::time::Duration;

/// The built-in law, with every call held 4 ms off the CPU first.
struct Waits(Box<dyn SineControlLaw + Send>);

impl SineControlLaw for Waits {
    fn name(&self) -> &str {
        self.0.name()
    }
    fn engage(
        &mut self,
        inputs: &TickInputs<'_>,
        values: &mut LawValues,
    ) -> Result<TickOutputs, LawFault> {
        std::thread::sleep(Duration::from_millis(4));
        self.0.engage(inputs, values)
    }
    fn tick(
        &mut self,
        inputs: &TickInputs<'_>,
        values: &mut LawValues,
    ) -> Result<TickOutputs, LawFault> {
        std::thread::sleep(Duration::from_millis(4));
        self.0.tick(inputs, values)
    }
    fn adjust(&mut self, key: &str, value: f64) -> Result<(), LawFault> {
        self.0.adjust(key, value)
    }
}

struct WaitsFactory(ServoBlendFactory);

impl SineLawFactory for WaitsFactory {
    fn build(&self, setup: &SineLawSetup<'_>) -> Result<Box<dyn SineControlLaw + Send>, LawFault> {
        Ok(Box::new(Waits(self.0.build(setup)?)))
    }
    fn describe(&self) -> LawDescriptor {
        self.0.describe()
    }
}

#[test]
fn the_check_does_not_charge_a_law_for_time_its_thread_spent_off_the_cpu() {
    let f = Arc::new(WaitsFactory(ServoBlendFactory {
        params: ServoBlendParams::default(),
    }));
    let case = SineCheckCase::Delay;
    let m = run_check_case(case, f, station_for(case)).expect("the case runs");
    assert!(
        !matches!(m.end, SineCaseEnd::LawFault(_)),
        "the case ended on a law fault: {:?}",
        m.end
    );
    let worst = m.worst_call_ms.expect("calls were timed");
    assert!(
        worst < m.budget_ms,
        "a call that waited 4 ms was charged {worst:.3} ms against its {:.2} ms budget",
        m.budget_ms
    );
    assert_eq!(m.misses, 0, "misses charged for waiting");
}
