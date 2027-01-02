"""Every member of each seedable test's setup, and whether a seed fills it.

`FIELDS[module]` lists dotted members of the configure request, `*` for a list's item, under three
names. `filled`: a seed of some object may set it. `left`: no seed sets it, and the draft keeps
its own. `never`: no seed sets it and none may, because it protects the article, the shaker or the
person's judgement (a drive ceiling or abort, the pretest's voltage, a limit, a gate, a cap, a
review). The shell lists every member under these before a seed is taken, so a new member of a setup
belongs here: a test compares the list with the protocol's schema and the wire's own types.
"""

from __future__ import annotations

KINDS = ('filled', 'left', 'never')

_LISTS = {
    'random': {
        'filled': """
            control.composite notes profile.abort_db profile.alarm_db
            profile.breakpoints.*.abort_db
            profile.breakpoints.*.alarm_db profile.breakpoints.*.freq_hz
            profile.breakpoints.*.psd_g2_hz profile.breakpoints.*.slope_db_oct
            schedule.full_level_s specification.document title
        """,
        'left': """
            acquisition.fs_hz acquisition.n_avg acquisition.n_pts article control.control_dof
            control.level_ramp_s control.soft_start_db control.soft_start_relax_db
            control.weights.*.channel control.weights.*.weight feasibility.crest_factor
            feasibility.moving_mass_lb.armature feasibility.moving_mass_lb.drive_adapter
            feasibility.moving_mass_lb.fixturing feasibility.moving_mass_lb.slip_table
            feasibility.moving_mass_lb.test_article
            feasibility.shaker operator profile.scale.by profile.scale.value record.streams
            schedule.levels.*.db schedule.levels.*.dwell_s schedule.mode specification.clause
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            control.coherence_floor control.damping control.drive_abort_vrms
            control.drive_ceiling_vrms control.max_lines_out control.max_loops_out
            control.max_sigma control.pretest.averages control.pretest.level_db
            control.pretest.max_vrms control.pretest.shaped control.pretest.start_vrms
            control.review_after_sysid control.shutdown_ramp_s control.trust_coherence
            control.trust_h_floor_frac limits.*.channel limits.*.kind limits.*.rows.*.ceiling
            limits.*.rows.*.freq_hz
        """,
    },
    'sine': {
        'filled': """
            notes profile.abort_db profile.alarm_db profile.label profile.rows.*.abort_db
            profile.rows.*.alarm_db profile.rows.*.freq_hz profile.rows.*.quantity
            profile.rows.*.value schedule.holds.*.seconds schedule.holds.*.sweeps
            schedule.levels_db test.band_hz test.direction test.dwell.cycles test.dwell.seconds
            test.dwell_mode test.freq_hz test.kind test.level_db test.path test.rate.hz_per_s
            test.rate.law test.rate.oct_per_min test.settle_k test.spacing test.start_hz
            test.steps_per_octave test.tracking_bw_hz specification.document title
        """,
        'left': """
            acquisition.fs_hz acquisition.tick_ms article cola.enabled cola.volts_pk
            cola.waveform control.composite control.law.id control.law.params
            control.tracking.hz control.tracking.kind control.tracking.pct
            control.weights.*.channel control.weights.*.weight
            feasibility.moving_mass_lb.armature feasibility.moving_mass_lb.drive_adapter
            feasibility.moving_mass_lb.fixturing feasibility.moving_mass_lb.slip_table
            feasibility.moving_mass_lb.test_article feasibility.shaker metadata.*.key
            metadata.*.label metadata.*.value operator profile.scale.by
            profile.scale.value record.streams
            schedule.full_level.seconds schedule.full_level.sweeps schedule.mode
            schedule.per_level.seconds schedule.per_level.sweeps schedule.start_db
            specification.clause test.end.cycles test.end.duration_s test.end.seconds
            test.end.sweeps
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            control.divergence_s control.fault_debounce_ticks control.law_budget
            control.law_misses control.max_rise_db_per_s control.max_step_db
            control.tracking.max_hz identification.gate_coherence identification.level_db
            identification.review identification.trust_coherence
            identification.trust_h_floor_frac limits.channels.*.channel
            limits.channels.*.profile.abort_db limits.channels.*.profile.alarm_db
            limits.channels.*.profile.label limits.channels.*.profile.rows.*.abort_db
            limits.channels.*.profile.rows.*.alarm_db limits.channels.*.profile.rows.*.freq_hz
            limits.channels.*.profile.rows.*.quantity limits.channels.*.profile.rows.*.value
            limits.channels.*.shared_name limits.drive_vpk_abort limits.drive_vpk_ceiling
            limits.kinematic_monitor limits.notch.drive_floor limits.notch.release_ramp_db_per_s
            limits.notch.smoothing_ticks
        """,
    },
    'srs': {
        'filled': """
            bands.bands_per_octave bands.f_hi_hz bands.f_lo_hz bands.q envelope.abort_db
            envelope.alarm_db envelope.per_band.*.abort_db envelope.per_band.*.alarm_db
            identification.nfft notes
            schedule.levels_db schedule.max_pulses_per_level schedule.pulses target.accel_g
            target.kind target.points specification.document title
        """,
        'left': """
            acquisition.fs_hz acquisition.pvss acquisition.ring_out_s article control.law.id
            control.law.params feasibility.moving_mass_lb.armature
            feasibility.moving_mass_lb.drive_adapter feasibility.moving_mass_lb.fixturing
            feasibility.moving_mass_lb.slip_table feasibility.moving_mass_lb.test_article
            feasibility.residual_disp_in feasibility.residual_velocity_ips feasibility.shaker
            identification.excitation metadata.*.key metadata.*.label
            metadata.*.value operator record.streams schedule.advance schedule.mode
            schedule.start_db spacing.compute_s spacing.cooling_s spacing.settling_s
            specification.clause synthesis.components.engine
            synthesis.components.rows.*.amplitude_g synthesis.components.rows.*.delay_s
            synthesis.components.rows.*.freq_hz synthesis.components.rows.*.half_cycles
            synthesis.components.rows.*.polarity synthesis.components.rows.*.zeta
            synthesis.engine synthesis.max_gain_db_per_iter synthesis.max_iters synthesis.tol_db
            target.scale.by target.scale.value
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            control.law_budget control.law_misses control.max_gain_rise_db control.max_pulses
            identification.h_floor_frac identification.level_db identification.max_vpk
            identification.min_mean_coherence identification.review
            limit_channels.channels.*.bound.accel_g limit_channels.channels.*.bound.bounds_g
            limit_channels.channels.*.bound.kind limit_channels.channels.*.channel
            limit_channels.channels.*.frf.freqs_hz limit_channels.channels.*.frf.mag
            limit_channels.headroom_db limits.abort_factor limits.drive_vpk_abort
            limits.drive_vpk_ceiling limits.kinematic.accel_g limits.kinematic.disp_pp_in
            limits.kinematic.velocity_ips limits.monitors.*.channel limits.monitors.*.kind
            limits.monitors.*.peak_ceiling limits.monitors.*.unit limits.peak_accel_g
        """,
    },
    'classical_shock': {
        'filled': """
            notes pulse.amplitude_g pulse.compensation.post_frac pulse.compensation.pre_frac
            pulse.compensation.shape pulse.compensation.symmetric pulse.duration_ms
            pulse.fall_frac pulse.polarity pulse.rise_frac pulse.shape schedule.levels_db
            schedule.max_pulses_per_level schedule.pulses specification.document title
        """,
        'left': """
            acquisition.fs_hz acquisition.pvss acquisition.srs.band_tol_db
            acquisition.srs.bands_per_octave acquisition.srs.f_hi_hz acquisition.srs.f_lo_hz
            article control.band_hz control.law.id control.law.params control.min_band_energy
            control.ref_floor_db control.tikhonov_floor feasibility.moving_mass_lb.armature
            feasibility.moving_mass_lb.drive_adapter feasibility.moving_mass_lb.fixturing
            feasibility.moving_mass_lb.slip_table feasibility.moving_mass_lb.test_article
            feasibility.residual_disp_in feasibility.residual_velocity_ips feasibility.shaker
            gunfire.rounds gunfire.rounds_per_min identification.band_hz
            identification.duration_s identification.nfft metadata.*.key metadata.*.label
            metadata.*.value operator pulse.scale.by pulse.scale.value record.streams
            schedule.advance schedule.mode
            schedule.start_db spacing.compute_s spacing.cooling_s spacing.settling_s
            specification.clause train.count train.spacing_s
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            control.coherence_floor control.divergence_pulses control.first_drive_ratio
            control.law_budget control.law_misses control.max_bin_rise_db
            control.max_peak_rise_db control.max_pulses identification.drive_vrms
            identification.level_db identification.min_mean_coherence
            identification.review limits.drive_vpk_abort limits.drive_vpk_ceiling
            limits.monitors.*.channel limits.monitors.*.kind limits.monitors.*.peak_ceiling limits.monitors.*.unit limits.peak_accel_g
            standard.name standard.overshoot_abort standard.tolerance_abort
        """,
    },
    'twr': {
        'filled': """
            acquisition.fs_hz correction.band_hz identification.band_hz
            identification.duration_s identification.nfft notes prep.detrend prep.highpass_hz
            prep.taper_frac reference.path reference.sha256 specification.document title
        """,
        'left': """
            adaptation.during_playback article control.alignment_frames
            control.law.id control.law.params correction.min_band_energy
            correction.ref_floor_db feasibility.disp_pkpk_in feasibility.kinematics_hp_hz
            feasibility.peak_accel feasibility.peak_velocity_ips identification.excitation
            inverse.tikhonov_floor metadata.*.key metadata.*.label metadata.*.value operator
            pads.post pads.pre prep.auto_resample prep.scale
            record.streams run.count run.duration_s run.schedule
            schedule.levels_db schedule.mode section.len section.start specification.clause
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            control.first_drive_ratio control.law_budget control.law_misses
            control.max_bin_rise_db control.max_peak_rise_db identification.drive_vrms
            identification.min_mean_coherence identification.review inverse.coherence_floor
            limits.divergence_plays limits.divergence_rise_frac limits.drive_clip_vpk
            limits.drive_vpk_ceiling limits.drive_vrms_limit limits.envelope_abort_frac
            limits.envelope_alarm_frac limits.envelope_debounce_samples
            limits.response_rms_limit schedule.gate_pct schedule.max_iterations
            schedule.on_gate_fail
        """,
    },
    'mixed': {
        'filled': """
            exclusion_hz notes parts.*.abort_db parts.*.alarm_db parts.*.amplitude_g
            parts.*.breakpoints.*.abort_db parts.*.breakpoints.*.alarm_db
            parts.*.breakpoints.*.freq_hz parts.*.breakpoints.*.psd_g2_hz
            parts.*.breakpoints.*.slope_db_oct parts.*.enabled parts.*.id parts.*.kind
            parts.*.level_g2_hz parts.*.name parts.*.profile parts.*.profile.abort_db
            parts.*.profile.alarm_db parts.*.profile.label parts.*.profile.rows.*.abort_db
            parts.*.profile.rows.*.alarm_db parts.*.profile.rows.*.freq_hz
            parts.*.profile.rows.*.quantity parts.*.profile.rows.*.value
            parts.*.schedule.band_hz parts.*.schedule.direction parts.*.schedule.end.cycles
            parts.*.schedule.end.duration_s parts.*.schedule.end.seconds
            parts.*.schedule.end.sweeps parts.*.schedule.freq_hz parts.*.schedule.kind
            parts.*.schedule.of parts.*.schedule.rate.hz_per_s parts.*.schedule.rate.law
            parts.*.schedule.rate.oct_per_min parts.*.schedule.ratio parts.*.schedule.start_hz
            parts.*.width_hz parts.*.width_share parts.*.window.off_s parts.*.window.on_s
            schedule.full_level_s specification.document title
        """,
        'left': """
            acquisition.fs_hz acquisition.n_avg acquisition.n_pts acquisition.tick_ms article
            control.composite control.control_dof control.floor_settle_s control.law.floor.id
            control.law.floor.params control.law.tones.id control.law.tones.params
            control.level_ramp_s control.part_ramp_s control.soft_start_db
            control.soft_start_relax_db control.tracking.hz control.tracking.kind
            control.weights.*.channel control.weights.*.weight feasibility.crest_factor
            feasibility.moving_mass_lb.armature feasibility.moving_mass_lb.drive_adapter
            feasibility.moving_mass_lb.fixturing feasibility.moving_mass_lb.slip_table
            feasibility.moving_mass_lb.test_article feasibility.shaker metadata.*.key
            metadata.*.label metadata.*.value operator record.streams schedule.levels.*.db
            schedule.levels.*.dwell_s schedule.mode specification.clause
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            control.coherence_floor control.damping control.drive_abort_vrms
            control.drive_ceiling_vrms control.law_guards.floor.law_budget
            control.law_guards.floor.law_misses control.law_guards.floor.max_change_db
            control.law_guards.tones.divergence_s control.law_guards.tones.fault_debounce_ticks
            control.law_guards.tones.law_budget control.law_guards.tones.law_misses
            control.law_guards.tones.max_rise_db_per_s control.law_guards.tones.max_step_db
            control.max_lines_out control.max_loops_out control.max_sigma
            control.pretest.averages control.pretest.level_db control.pretest.max_vrms
            control.pretest.shaped control.pretest.start_vrms control.review_after_sysid
            control.shutdown_ramp_s control.trust_coherence control.trust_h_floor_frac
            limits.channels.*.channel limits.channels.*.kind limits.channels.*.rows.*.ceiling
            limits.channels.*.rows.*.freq_hz limits.drive_vpk_abort limits.drive_vpk_ceiling
            limits.kinematic_monitor
        """,
    },
    'mimo_random': {
        'filled': """
            channels.controls.*.abort_db channels.controls.*.alarm_db
            channels.controls.*.channel estimation.fs_hz estimation.n_pts notes
            reference.freqs_hz reference.im reference.kind reference.n reference.path
            reference.re reference.sha256 schedule.full_level_s specification.document title
        """,
        'left': """
            article backend.kind channels.article_mass_lb channels.drives.*.channel
            channels.drives.*.moving_mass_lb channels.drives.*.shaker control.frf
            control.level_ramp_s control.soft_start_db
            estimation.frames_per_loop estimation.memory_loops estimation.overlap
            estimation.window identification.frames law.id law.params operator record.streams
            schedule.levels.*.db schedule.levels.*.dwell_s schedule.mode
            space.dof_bands.*.alarm_db space.dofs space.drive_transform.cols
            space.drive_transform.rows space.drive_transform.values space.kind
            space.response_transform.cols space.response_transform.rows
            space.response_transform.values specification.clause
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            channels.drives.*.abort_vrms channels.drives.*.ceiling_vrms channels.drives.*.peak_v
            channels.limits.*.abort_margin_db channels.limits.*.ceiling
            channels.limits.*.channel channels.reference_limits.abort_margin_db
            channels.reference_limits.sha256 channels.virtual_limits.*.abort_margin_db
            channels.virtual_limits.*.ceiling channels.virtual_limits.*.label
            channels.virtual_limits.*.unit channels.virtual_limits.*.weights
            channels.virtual_limits.*.weights_im control.abort_bands_per_octave control.abort_on
            control.cap_down_db control.cap_up_db control.law_budget control.law_misses
            control.max_lines_out control.max_lines_out_percent control.max_loops_out
            control.shutdown_ramp_s identification.coherence_floor
            identification.condition_limit identification.level_db identification.noise_frames
            identification.review identification.start_vrms space.dof_bands.*.abort_db
        """,
    },
    'mimo_sine': {
        'filled': """
            channels.controls.*.channel channels.controls.*.phase.*.freq_hz
            channels.controls.*.phase.*.phase_deg channels.controls.*.profile.abort_db
            channels.controls.*.profile.alarm_db channels.controls.*.profile.label
            channels.controls.*.profile.rows.*.abort_db
            channels.controls.*.profile.rows.*.alarm_db
            channels.controls.*.profile.rows.*.freq_hz
            channels.controls.*.profile.rows.*.quantity channels.controls.*.profile.rows.*.value
            notes phase_specified schedule.full_level.seconds schedule.full_level.sweeps
            schedule.levels_db schedule.per_level.seconds schedule.per_level.sweeps test.band_hz
            test.direction test.dwell.cycles test.dwell.seconds test.end.cycles
            test.end.duration_s test.end.seconds test.end.sweeps test.freq_hz
            test.frequencies_hz test.kind test.rate.hz_per_s test.rate.law test.rate.oct_per_min
            test.spacing test.start_hz test.steps_per_octave specification.document title
        """,
        'left': """
            acquisition.fs_hz acquisition.tick_ms article channels.drives.*.channel
            control.law.id control.law.params control.rotation_cap_deg control.tracking.hz
            control.tracking.kind control.tracking.pct feasibility.shakers.*.drive
            feasibility.shakers.*.moving_mass_lb.armature
            feasibility.shakers.*.moving_mass_lb.drive_adapter
            feasibility.shakers.*.moving_mass_lb.fixturing
            feasibility.shakers.*.moving_mass_lb.slip_table
            feasibility.shakers.*.moving_mass_lb.test_article feasibility.shakers.*.shaker
            identification.frames identification.resolution_hz metadata.*.key metadata.*.label
            metadata.*.value operator record.streams requests.honour requests.max_hold_s
            requests.min_slow_factor schedule.mode schedule.start_db specification.clause
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            channels.drives.*.abort_vpk channels.drives.*.ceiling_vpk control.abort_ticks
            control.divergence_s control.law_budget control.law_misses control.max_rise_db_per_s
            control.max_step_db control.tracking.max_hz identification.gate_coherence
            identification.level_db identification.review identification.trust_coherence
            limits.channels.*.channel limits.channels.*.profile.abort_db
            limits.channels.*.profile.alarm_db limits.channels.*.profile.label
            limits.channels.*.profile.rows.*.abort_db limits.channels.*.profile.rows.*.alarm_db
            limits.channels.*.profile.rows.*.freq_hz limits.channels.*.profile.rows.*.quantity
            limits.channels.*.profile.rows.*.value limits.channels.*.shared_name
            limits.kinematic_monitor limits.notch.near_bound_db
            limits.notch.release_hysteresis_db limits.notch.release_ramp_db_per_s
            limits.notch.smoothing_ticks
        """,
    },
    'mimo_shock': {
        'filled': """
            acquisition.fs_hz control.law.id control.law.params notes schedule.full_level_pulses
            target.bands.bands_per_octave target.bands.f_hi_hz target.bands.f_lo_hz target.bands.q
            target.controls.*.polarity
            target.controls.*.synthesis.components.engine
            target.controls.*.synthesis.components.rows.*.amplitude_g
            target.controls.*.synthesis.components.rows.*.delay_s
            target.controls.*.synthesis.components.rows.*.freq_hz
            target.controls.*.synthesis.components.rows.*.half_cycles
            target.controls.*.synthesis.components.rows.*.polarity
            target.controls.*.synthesis.components.rows.*.zeta
            target.controls.*.synthesis.engine target.controls.*.synthesis.max_gain_db_per_iter
            target.controls.*.synthesis.max_iters target.controls.*.synthesis.tol_db
            target.controls.*.target.accel_g target.controls.*.target.kind
            target.controls.*.target.points target.kind target.pulses.*.amplitude_g
            target.pulses.*.compensation.post_frac target.pulses.*.compensation.pre_frac
            target.pulses.*.compensation.shape target.pulses.*.compensation.symmetric
            target.pulses.*.duration_ms target.pulses.*.fall_frac target.pulses.*.polarity
            target.pulses.*.rise_frac target.pulses.*.shape target.standard target.tolerance_db
            timing.mode specification.document title
        """,
        'left': """
            acquisition.band_hz acquisition.lead_s acquisition.record_len
            article channels.controls.*.channel channels.drives.*.channel
            control.scaled_aborts control.seed_budget_s identification.frames
            metadata.*.key metadata.*.label metadata.*.value operator record.streams
            schedule.levels_db schedule.mode spacing.compute_s spacing.cooling_s
            spacing.settling_s specification.clause timing.delays_s
            timing.window_s
        """,
        'never': """
            schedule.aborts_off_db
            channels.drives.*.abort_vpk channels.drives.*.ceiling_vpk
            channels.limits.*.abort_peak channels.limits.*.channel control.abort_db
            control.divergence_drive_ratio control.divergence_pulses control.first_drive_ratio
            control.law_budget control.law_misses control.max_band_growth_db
            control.max_displacement_in control.max_growth_db control.max_pulses
            control.max_velocity_ips identification.coherence_floor identification.drive_vrms
            identification.review schedule.max_pulses_per_level verdict
        """,
    },
    'mimo_mixed': {
        'filled': """
            estimation.fs_hz estimation.n_pts exclusion_hz full_level_duration_s notes
            parts.*.body.abort_db parts.*.body.alarm_db parts.*.body.amplitude.*.g_pk
            parts.*.body.amplitude.*.kind parts.*.body.amplitude.*.rows.*.abort_db
            parts.*.body.amplitude.*.rows.*.alarm_db parts.*.body.amplitude.*.rows.*.freq_hz
            parts.*.body.amplitude.*.rows.*.quantity parts.*.body.amplitude.*.rows.*.value
            parts.*.body.amplitude.g_pk parts.*.body.amplitude.kind
            parts.*.body.amplitude.rows.*.abort_db parts.*.body.amplitude.rows.*.alarm_db
            parts.*.body.amplitude.rows.*.freq_hz parts.*.body.amplitude.rows.*.quantity
            parts.*.body.amplitude.rows.*.value parts.*.body.kind parts.*.body.phase_deg
            parts.*.body.phases_stated parts.*.body.schedule.direction
            parts.*.body.schedule.for_cycles parts.*.body.schedule.for_s
            parts.*.body.schedule.hi_hz parts.*.body.schedule.hz parts.*.body.schedule.kind
            parts.*.body.schedule.law parts.*.body.schedule.lo_hz parts.*.body.schedule.of
            parts.*.body.schedule.rate parts.*.body.schedule.ratio
            parts.*.body.schedule.segments parts.*.body.schedule.start_hz
            parts.*.body.schedule.target.duration_s parts.*.body.schedule.target.kind
            parts.*.body.schedule.target.n parts.*.body.schedule.target.s
            parts.*.body.schedule.target.sweeps parts.*.body.statement.coherence
            parts.*.body.statement.db parts.*.body.statement.kind
            parts.*.body.statement.level_g2_hz parts.*.body.statement.values
            parts.*.body.width.hz parts.*.body.width.kind parts.*.body.width.share
            parts.*.enabled parts.*.id parts.*.name parts.*.window.off_s parts.*.window.on_s
            reference.freqs_hz reference.im reference.kind reference.n reference.path
            reference.re reference.sha256 specification.document title
        """,
        'left': """
            article article_mass_lb control_tick_s controls crest_factor drives.*.channel_index
            drives.*.moving_mass drives.*.moving_mass.armature_lb
            drives.*.moving_mass.drive_adapter_lb drives.*.moving_mass.fixturing_lb
            drives.*.moving_mass.slip_table_lb drives.*.moving_mass.test_article_lb
            drives.*.shaker estimation.frames_per_loop estimation.memory_loops
            estimation.overlap estimation.window floor_settle_s frf_mode identification.frames
            identification.tolerance_db law.bands.id law.fill_rule.id
            law.floor.id law.floor.params law.tones.id law.tones.params level_ramp_s
            metadata.*.key metadata.*.label metadata.*.value operator part_ramp_s record.streams
            schedule.dwell_s schedule.mode schedule.start_db schedule.table_db seed
            soft_start_db soft_start_relax_db specification.clause
            tracking_hz
        """,
        'never': """
            schedule.aborts_off_db schedule.alarms_off_db
            caps.down_db caps.up_db drive_clip_sigma drives.*.abort_vpk drives.*.abort_vrms
            drives.*.ceiling_vrms drives.*.peak_v drives.*.pretest_max_vrms
            gates.coherence_threshold gates.condition_threshold
            identification.below_reference_db identification.max_steps
            identification.noise_frames identification.start_vrms limits.*.abort_margin_db
            limits.*.ceiling_psd limits.*.channel_index
            law.ceiling_rule.id protections.divergence_floor_db
            protections.divergence_loops protections.envelope_abort_lines
            protections.envelope_abort_percent protections.overload_fraction
            protections.settle_loops shutdown_ramp_s
        """,
    },
    'mimo_twr': {
        'filled': """
            conditioning.fix_ends conditioning.highpass_hz conditioning.remove_mean
            fs_hz notes reference.columns.*.channel reference.columns.*.column reference.sha256
            specification.document title
        """,
        'left': """
            article band_hz channels.*.channel channels.*.role channels.*.weight
            conditioning.lead_in_s conditioning.lead_out_s identification.grid_points
            ladder.correct_between_repeats ladder.end_on_repeat_miss ladder.mode
            ladder.repeats.count ladder.repeats.duration_s ladder.repeats.kind ladder.rung_rule
            ladder.rungs_db law.id law.params metadata.*.key metadata.*.label metadata.*.value
            operator prediction.displacement_pkpk prediction.judge_reachable
            prediction.peak_velocity record.streams specification specification.clause
        """,
        'never': """
            ladder.aborts_off_db ladder.alarms_off_db
            channels.*.ceiling_vpk channels.*.gate_pct channels.*.limit.peak
            channels.*.limit.rms_window_s channels.*.limit.running_rms
            identification.coherence_floor identification.level_db identification.level_rule
            identification.max_drive_vrms ladder.max_plays_per_rung limits.divergence_plays
            limits.first_drive_ratio limits.law_misses limits.max_line_rise_db
            limits.max_peak_rise_db limits.unseen_peak_alarm_pct limits.unseen_peak_stop_pct
            limits.unseen_share_alarm_pct limits.unseen_share_stop_pct
            tolerances.envelope_abort_frac tolerances.envelope_alarm_frac
            tolerances.envelope_points_out tolerances.gate_pct
        """,
    },
    'playback': {
        'filled': """
            drive.folder drive.sha256 notes specification.document title
        """,
        'left': """
            article capture.run_name level_db map metadata.*.key metadata.*.label
            metadata.*.value operator post_roll_s pre_roll_s record.streams specification.clause
        """,
        'never': """
            ceiling_v
        """,
    },
}

#: the members by module and kind
FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    module: {kind: tuple(lists[kind].split()) for kind in KINDS}
    for module, lists in _LISTS.items()}
