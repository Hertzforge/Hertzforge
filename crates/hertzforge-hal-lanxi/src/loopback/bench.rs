//! The modules of the test, read all the time and played on when asked.

use super::signal::{signal, TONE_AT};
use super::{End, Settings, Take, GAIN, TRIP_V};
use crate::backend::LanXiBackend;
use hertzforge_hal::{Backend, HalError, InputRead};
use hertzforge_lanxi_proto::generator::{word, Generator, StreamedOutput, FILL_SAMPLES};
use hertzforge_lanxi_proto::{Client, HttpError};
use std::io::{ErrorKind, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Instant;

/// Samples the module is kept ahead by once it plays, past what it has to be sent first.
const SPARE: usize = 6_000;
/// How long the first samples are given to reach the module before it is started.
const FILLING_S: f64 = 0.1;
/// Frames in a read.
const BLOCK: usize = 256;

pub(super) struct Bench {
    pub backend: LanXiBackend,
    set: Settings,
    /// One for each module, with its outputs' numbers.
    generators: Vec<(Generator, Vec<u32>)>,
    /// What each input read, volts.
    heard: Vec<Vec<f64>>,
    block: Vec<f32>,
    /// Signals played so far.
    takes: usize,
}

impl Bench {
    /// `backend` is running.
    pub fn new(backend: LanXiBackend, set: Settings) -> Self {
        let on = |module: usize| {
            let all = set.cables.iter().filter(move |c| c.output.0 == module);
            all.map(|c| c.output.1).collect()
        };
        let generator = |addr| Generator::new(Client::new(addr, set.limits.timeouts));
        let modules = set.modules.iter().enumerate();
        let inputs = set.inputs.len();
        Bench {
            generators: modules.map(|(k, a)| (generator(*a), on(k))).collect(),
            heard: vec![Vec::new(); inputs],
            block: vec![0.0; BLOCK * inputs],
            takes: 0,
            backend,
            set,
        }
    }

    pub fn rate(&self) -> f64 {
        f64::from(self.set.rate)
    }

    /// Frames read.
    fn now(&self) -> usize {
        self.heard[0].len()
    }

    /// Read a block, waiting for it if need be, and any more that are there already.
    fn pump(&mut self) -> Result<(), String> {
        let text = |e: HalError| e.to_string();
        loop {
            if let InputRead::Frames(n) = self.backend.read_input(&mut self.block).map_err(text)? {
                let width = self.heard.len();
                let mut loud = None;
                for frame in self.block[..n * width].chunks(width) {
                    for (i, v) in frame.iter().map(|v| f64::from(*v)).enumerate() {
                        self.heard[i].push(v);
                        if v.abs() > TRIP_V {
                            loud = loud.or(Some((i, v)));
                        }
                    }
                }
                if let Some((i, v)) = loud {
                    let (what, were) = match self.set.cables.len() {
                        1 => ("the input".to_string(), "the output was"),
                        _ => (self.set.input_name(i), "every output was"),
                    };
                    return Err(format!(
                        "{what} read {v:.2} V, more than this test ever sends, so {were} stopped"
                    ));
                }
            }
            // A read waits for a block that is not there, so it is asked only for one that is.
            if self.backend.ready().map_err(text)? < BLOCK as u64 {
                return Ok(());
            }
        }
    }

    fn listen(&mut self, seconds: f64) -> Result<(), String> {
        let until = self.now() + (seconds * self.rate()) as usize;
        while self.now() < until {
            self.pump()?;
        }
        Ok(())
    }

    /// Read the inputs with the outputs off.
    pub fn quiet(&mut self, seconds: f64) -> Result<&[Vec<f64>], String> {
        self.heard.iter_mut().for_each(Vec::clear);
        self.listen(seconds)?;
        Ok(&self.heard)
    }

    /// Tell every output to stop, whether or not another module answers.
    fn stop(&self) -> Result<(), String> {
        let answers: Vec<Result<_, HttpError>> = std::thread::scope(|s| {
            let ask = |(g, numbers): &(Generator, Vec<u32>)| g.stop(numbers);
            let asked: Vec<_> = self
                .generators
                .iter()
                .map(|g| s.spawn(move || ask(g)))
                .collect();
            let answer = |t: std::thread::ScopedJoinHandle<_>| t.join();
            asked
                .into_iter()
                .map(|t| answer(t).unwrap_or(Err(HttpError::Malformed("no answer"))))
                .collect()
        });
        let failed = answers.into_iter().enumerate().find_map(|(k, a)| {
            let e = a.err()?;
            Some(format!("{}, stopping: {e}", self.generator_name(k)))
        });
        failed.map_or(Ok(()), Err)
    }

    fn generator_name(&self, module: usize) -> String {
        match self.set.modules.len() {
            1 => "the LAN-XI generator".into(),
            _ => format!("the LAN-XI generator of {}", self.set.module_name(module)),
        }
    }

    /// Play every output's signal at once, each at its own of `levels` of digital full
    /// scale, with `tone` samples of tone. All of them are told to stop whatever happens.
    pub fn play(&mut self, levels: &[f64], tone: usize, end: End) -> Result<Take, String> {
        self.heard.iter_mut().for_each(Vec::clear);
        let played = self.play_to_end(levels, tone, end);
        let stopped = self.stop();
        self.takes += 1;
        // Kept whether or not it went well: one that did not is the one to look at.
        if let Some(folder) = &self.set.recordings {
            let frames = 0..self.now();
            let bytes: Vec<u8> = frames
                .flat_map(|k| self.heard.iter().map(move |v| v[k] as f32))
                .flat_map(f32::to_le_bytes)
                .collect();
            let file = folder.join(format!("signal-{:02}.f32", self.takes));
            std::fs::write(&file, bytes)
                .map_err(|e| format!("{} was not written: {e}", file.display()))?;
        }
        let take = played?;
        stopped?;
        Ok(take)
    }

    fn play_to_end(&mut self, levels: &[f64], tone: usize, end: End) -> Result<Take, String> {
        let total = TONE_AT + tone;
        // A signal ended by a command goes on until the command.
        let last = if end == End::Stop { usize::MAX } else { total };
        let mut feeds = self.set_up(levels)?;
        let until = Instant::now() + self.set.limits.quiet;
        let fill = FILL_SAMPLES + SPARE;
        while !all_to(&mut feeds, fill.min(last))? {
            if Instant::now() > until {
                let taken = feeds.iter().map(Feed::taken).min().unwrap_or(0);
                return Err(format!(
                    "the LAN-XI generator, being filled: it took only {taken} samples"
                ));
            }
            self.pump()?;
        }
        // What this end has sent the module may not have read yet, and it does not say.
        self.listen(FILLING_S)?;
        let start_sent = self.start(until)?;
        self.pump()?;
        let start_answered = self.now();
        loop {
            let out = self.now() - start_sent;
            let done = all_to(&mut feeds, (out + fill).min(last))?;
            match end {
                End::Stop if out >= total => break,
                End::Dry | End::Close if done && feeds.iter().all(|f| f.sent == last) => break,
                _ => self.pump()?,
            }
        }
        let sent = feeds[0].sent;
        if end == End::Close {
            feeds.clear();
        }
        let after = (FILL_SAMPLES + SPARE) as f64 / self.rate() + 1.0;
        if end != End::Stop {
            self.listen(after)?;
        }
        self.pump()?;
        let stop_sent = self.now();
        self.stop()?;
        self.listen(after)?;
        Ok(Take {
            heard: self.heard.clone(),
            start_sent,
            start_answered,
            stop_sent,
            sent,
        })
    }

    /// Set every output up and connect to it, in the order of the cables.
    fn set_up(&self, levels: &[f64]) -> Result<Vec<Feed>, String> {
        let mut feeds: Vec<Option<Feed>> = levels.iter().map(|_| None).collect();
        // What readies a set is sent the master last, and the master is the first.
        for (k, (generator, numbers)) in self.generators.iter().enumerate().rev() {
            let failed = |what: &str, e: String| format!("{}, {what}: {e}", self.generator_name(k));
            let _ = generator
                .prepare(numbers)
                .map_err(|e| failed("getting ready", e.to_string()))?;
            let setups: Vec<StreamedOutput> = numbers
                .iter()
                .map(|number| StreamedOutput {
                    number: *number,
                    gain: GAIN,
                    rate: self.set.rate,
                })
                .collect();
            let ports = generator
                .set_up(&setups)
                .map_err(|e| failed("being set up", e.to_string()))?;
            for (number, at) in numbers.iter().zip(ports) {
                let addr = SocketAddr::from((*self.set.modules[k].ip(), at.port));
                let socket = TcpStream::connect_timeout(&addr, self.set.limits.timeouts.connect)
                    .and_then(|s| {
                        s.set_nodelay(true)?;
                        s.set_nonblocking(true)?;
                        Ok(s)
                    })
                    .map_err(|e| failed("connecting to its stream", e.to_string()))?;
                let mine = |c: &super::Cable| c.output == (k, *number);
                let voice = self.set.cables.iter().position(mine).unwrap_or(0);
                feeds[voice] = Some(Feed {
                    socket,
                    waiting: Vec::new(),
                    sent: 0,
                    level: levels[voice],
                    voice,
                });
            }
        }
        Ok(feeds.into_iter().flatten().collect())
    }

    /// Start every output on one command, and say how many frames had been read when it was
    /// sent. In a set each module is told first, and the last command, to the master, begins
    /// them all (page 67).
    fn start(&mut self, until: Instant) -> Result<usize, String> {
        let set = self.generators.len() > 1;
        if set {
            for k in (0..self.generators.len()).rev() {
                let (generator, numbers) = self.generators[k].clone();
                self.told(k, until, || generator.start(&numbers))?;
            }
        }
        let (generator, numbers) = self.generators[0].clone();
        self.told(0, until, || match set {
            true => generator.apply(),
            false => generator.start(&numbers),
        })
    }

    /// Send a command until it is taken. A refusal is the one answer that says it was not
    /// (page 93), and a module that has not read its samples yet gives one.
    fn told<T>(
        &mut self,
        module: usize,
        until: Instant,
        command: impl Fn() -> Result<T, HttpError>,
    ) -> Result<usize, String> {
        loop {
            self.pump()?;
            let at = self.now();
            match command() {
                Ok(_) => return Ok(at),
                Err(HttpError::Refused { .. }) if Instant::now() < until => {}
                Err(e) => return Err(format!("{}, starting: {e}", self.generator_name(module))),
            }
        }
    }
}

/// The connection to an output, and its signal's next sample.
struct Feed {
    socket: TcpStream,
    waiting: Vec<u8>,
    sent: usize,
    level: f64,
    voice: usize,
}

/// Send each up to sample `to`. True when every connection took all of it.
fn all_to(feeds: &mut [Feed], to: usize) -> Result<bool, String> {
    let mut all = true;
    for f in feeds {
        all &= f.to(to)?;
    }
    Ok(all)
}

impl Feed {
    /// Send up to sample `to`, as far as the connection takes it. True when it took all.
    fn to(&mut self, to: usize) -> Result<bool, String> {
        while self.sent < to {
            let v = self.level * signal(self.voice, self.sent);
            self.waiting.extend(word(v).map_err(|e| e.to_string())?);
            self.sent += 1;
        }
        while !self.waiting.is_empty() {
            match self.socket.write(&self.waiting) {
                Ok(0) => return Err("the LAN-XI module closed the generator's stream".into()),
                Ok(n) => {
                    self.waiting.drain(..n);
                }
                Err(e) if e.kind() == ErrorKind::WouldBlock => return Ok(false),
                Err(e) if e.kind() == ErrorKind::Interrupted => {}
                Err(e) => return Err(format!("the generator's stream was lost: {e}")),
            }
        }
        Ok(true)
    }

    fn taken(&self) -> usize {
        self.sent - self.waiting.len().div_ceil(4)
    }
}
