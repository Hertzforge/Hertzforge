//! Print the waveform replication structures: sizes, rate, delays, noise, full-level
//! drives, conditioning, how strongly each control's cross paths compare with its own
//! drive's path, and whether a law that corrects each drive from its own control alone
//! contracts on each line. With `--speed`, time the jointed stepper on the largest
//! structure over a long record, and the simulator backend playing the same record
//! frame by frame with the structure's noise.
//!
//! `cargo run --release -p hertzforge-hal-sim --example twr_structures [-- --speed]`

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable};
use hertzforge_hal::{AcquisitionConfig, Backend};
use hertzforge_hal_sim::plants::{TwrStructure, TWR_BAND_HZ, TWR_RATE_HZ};
use hertzforge_hal_sim::{JointedPlant, MatrixStack, SimConfig, C64};
use hertzforge_sdm::linalg;
use std::time::Instant;

fn band_grid(n: usize) -> Vec<f64> {
    let (lo, hi) = TWR_BAND_HZ;
    (0..n)
        .map(|k| lo * (hi / lo).powf(k as f64 / (n - 1) as f64))
        .collect()
}

/// Per line, the largest over paired controls `i` of `max_{j != i} |H_ij| / |H_ii|`.
fn coupling(h: &MatrixStack, nc: usize) -> Vec<f64> {
    let (lines, _, nd) = h.dims();
    let np = nc.min(nd);
    (0..lines)
        .map(|k| {
            (0..np)
                .map(|i| {
                    let d = h.get(k, i, i).norm();
                    (0..nd)
                        .filter(|&j| j != i)
                        .map(|j| h.get(k, i, j).norm() / d)
                        .fold(0.0, f64::max)
                })
                .fold(0.0, f64::max)
        })
        .collect()
}

/// The spectral radius of `I - g B diag(B)^-1` on line `k`, `B` the paired square block.
fn paired_radius(h: &MatrixStack, k: usize, n: usize, g: f64) -> f64 {
    let m: Vec<C64> = (0..n * n)
        .map(|e| {
            let (i, j) = (e / n, e % n);
            let id = if i == j { 1.0 } else { 0.0 };
            C64::new(id, 0.0) - h.get(k, i, j) / h.get(k, j, j) * g
        })
        .collect();
    let mut v: Vec<C64> = (0..n)
        .map(|i| C64::new(1.0 + 0.1 * i as f64, 0.3 - 0.2 * i as f64))
        .collect();
    let mut log_growth = 0.0;
    let (warm, count) = (300, 300);
    for it in 0..warm + count {
        let w: Vec<C64> = (0..n)
            .map(|i| (0..n).fold(C64::new(0.0, 0.0), |a, j| a + m[i * n + j] * v[j]))
            .collect();
        let norm = w.iter().map(|c| c.norm_sqr()).sum::<f64>().sqrt();
        if it >= warm {
            log_growth += norm.ln();
        }
        v = w.into_iter().map(|c| c / norm).collect();
    }
    (log_growth / count as f64).exp()
}

fn median(mut v: Vec<f64>) -> f64 {
    v.sort_by(f64::total_cmp);
    v[v.len() / 2]
}

fn report(s: TwrStructure) {
    let p: JointedPlant = s.structure();
    let (n_out, n_d) = s.dims();
    let nc = s.n_controls();
    println!("\n{}  ({n_out} x {n_d}, {nc} controls)", s.name());
    println!("  {}", s.description());
    println!(
        "  rate {} Hz, full level {} g rms per control, noise {:.1e} g rms (seed {:#x})",
        s.rate_hz(),
        s.full_level_g_rms(),
        s.noise_level(),
        s.noise_seed()
    );
    let delays: Vec<String> = (0..n_out)
        .map(|i| format!("{:.3}", s.path_delay_s(i, 0).0 * TWR_RATE_HZ))
        .collect();
    println!(
        "  modal path delay per output, samples: {}",
        delays.join(" ")
    );
    for d in &p.delayed_paths {
        println!(
            "  delayed path: drive {} to output {}, gain {} g/V, {:.3} samples",
            d.drive + 1,
            d.output + 1,
            d.gain,
            s.path_delay_s(d.output, d.drive).1.unwrap() * TWR_RATE_HZ
        );
    }
    let drv: Vec<String> = s
        .full_level_drive_rms()
        .iter()
        .map(|v| format!("{v:.3}"))
        .collect();
    println!("  full-level drive rms, V: {}", drv.join(" "));
    let refs: Vec<String> = p
        .modes
        .iter()
        .map(|m| format!("{:.0}Hz:{:.2e}", m.f_hz, m.reference_amplitude))
        .collect();
    println!("  reference amplitudes: {}", refs.join(" "));
    let f = band_grid(2000);
    let h = p.frf_at_envelope(&f, TWR_RATE_HZ, &vec![0.0; p.modes.len()]);
    let mut hc = MatrixStack::zeros(f.len(), nc, n_d);
    for k in 0..f.len() {
        for i in 0..nc {
            for j in 0..n_d {
                hc.set(k, i, j, h.get(k, i, j));
            }
        }
    }
    let cond = linalg::condition_numbers(&hc).unwrap();
    let (cmax, kmax) = cond
        .iter()
        .enumerate()
        .fold((0.0, 0), |a, (k, &c)| if c > a.0 { (c, k) } else { a });
    println!(
        "  condition number: median {:.1}, largest {:.1} at {:.1} Hz",
        median(cond.clone()),
        cmax,
        f[kmax]
    );
    let r = coupling(&hc, nc);
    let over = r.iter().filter(|&&x| x > 1.0).count();
    let (rmax, kr) = r
        .iter()
        .enumerate()
        .fold((0.0, 0), |a, (k, &c)| if c > a.0 { (c, k) } else { a });
    println!(
        "  coupling (largest cross path over own drive's path, paired rows): median {:.3}, largest {:.1} at {:.1} Hz, over 1 on {} of {} lines",
        median(r.clone()),
        rmax,
        f[kr],
        over,
        r.len()
    );
    if n_d <= nc {
        for g in [0.1, 0.5, 1.0] {
            let rad: Vec<f64> = (0..f.len())
                .map(|k| paired_radius(&hc, k, n_d, g))
                .collect();
            let bad: Vec<usize> = (0..f.len()).filter(|&k| rad[k] > 1.0).collect();
            let worst = rad.iter().cloned().fold(0.0, f64::max);
            let span = bad
                .first()
                .map(|&a| format!("{:.1} to {:.1} Hz", f[a], f[*bad.last().unwrap()]))
                .unwrap_or_else(|| "none".into());
            println!(
                "  paired at gain {g}: radius over 1 on {} of {} lines ({span}), largest {worst:.4}",
                bad.len(),
                f.len()
            );
        }
    }
}

fn speed() {
    let s = TwrStructure::Linear24x12;
    let p = s.structure();
    let fs = s.rate_hz();
    let (n_out, n_d) = s.dims();
    let frames = 131_072usize;
    let mut rng: u64 = 0x5EED;
    let drive: Vec<f64> = (0..frames * n_d)
        .map(|_| {
            rng ^= rng << 13;
            rng ^= rng >> 7;
            rng ^= rng << 17;
            0.1 * ((rng >> 11) as f64 / (1u64 << 53) as f64 - 0.5)
        })
        .collect();
    let mut out = vec![0.0; frames * n_out];
    let mut st = p.stepper(fs).unwrap();
    let t0 = Instant::now();
    for k in 0..frames {
        st.step(
            &drive[k * n_d..(k + 1) * n_d],
            &mut out[k * n_out..(k + 1) * n_out],
        );
    }
    let el = t0.elapsed().as_secs_f64();
    let sim_s = frames as f64 / fs;
    println!(
        "stepper {}: {frames} frames ({sim_s} s at {fs} Hz), {n_out} inputs x {n_d} outputs, {} modes: {el:.3} s wall, {:.4} s per simulated second, checksum {:.6e}",
        s.name(),
        p.modes.len(),
        el / sim_s,
        out.iter().map(|v| v.abs()).sum::<f64>()
    );
    let mut t = ChannelTable::new();
    for k in 0..n_out + n_d {
        let mut c = Channel::new(k as u32 + 1);
        c.role = if k < n_out {
            ChannelRole::Control
        } else {
            ChannelRole::Drive
        };
        c.range_max = 1e9;
        t.channels.push(c);
    }
    let mut b = SimConfig::new()
        .sample_rate_hz(fs)
        .plant(s.build().model)
        .noise_level(s.noise_level())
        .seed(s.noise_seed())
        .shared_clock(true)
        .build();
    b.open().unwrap();
    b.configure(&t, &AcquisitionConfig::new(fs, 256)).unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    let mut frame = vec![0.0f32; n_d];
    let mut buf = vec![0.0f32; n_out];
    let mut got = vec![0.0f32; frames * n_out];
    let t0 = Instant::now();
    for k in 0..frames {
        for (f, &d) in frame.iter_mut().zip(&drive[k * n_d..(k + 1) * n_d]) {
            *f = d as f32;
        }
        b.write_drive(&frame).unwrap();
        b.read_input(&mut buf).unwrap();
        got[k * n_out..(k + 1) * n_out].copy_from_slice(&buf);
    }
    let el = t0.elapsed().as_secs_f64();
    println!(
        "backend {}: {frames} frames frame by frame with noise: {el:.3} s wall, {:.4} s per simulated second, checksum {:.6e}",
        s.name(),
        el / sim_s,
        got.iter().map(|v| v.abs() as f64).sum::<f64>()
    );
}

fn main() {
    if std::env::args().any(|a| a == "--speed") {
        speed();
        return;
    }
    for s in TwrStructure::ALL {
        report(s);
    }
}
