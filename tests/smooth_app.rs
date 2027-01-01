// rustc --edition=2021 --target x86_64-unknown-linux-musl -O tests/smooth_app.rs
use std::env;
use std::fs::OpenOptions;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread::{sleep, spawn};
use std::time::Duration;

static STOP: AtomicBool = AtomicBool::new(false);
extern "C" {
    fn signal(sig: i32, handler: extern "C" fn(i32)) -> usize;
}
extern "C" fn terminate(_: i32) {
    STOP.store(true, Ordering::Relaxed);
}

fn serve(mut stream: TcpStream, version: &str) -> io::Result<()> {
    stream.set_read_timeout(Some(Duration::from_secs(10)))?;
    stream.set_write_timeout(Some(Duration::from_secs(10)))?;
    let mut reader = BufReader::new(&stream);
    let mut line = String::new();
    reader.read_line(&mut line)?;
    let path = line.split_whitespace().nth(1).unwrap_or("").to_string();
    let mut size = 0usize;
    loop {
        line.clear();
        if reader.read_line(&mut line)? == 0 { return Ok(()); }
        if line == "\r\n" { break; }
        if let Some(n) = line.to_ascii_lowercase().strip_prefix("content-length:") {
            size = n.trim().parse().unwrap_or(0);
        }
    }
    let mut body = version.to_owned();
    if path == "/upload" {
        let mut hash = 0xcbf29ce484222325u64;
        let mut buf = [0; 16384];
        for i in (0..size).step_by(buf.len()) {
            let n = buf.len().min(size - i);
            reader.read_exact(&mut buf[..n])?;
            for &b in &buf[..n] {
                hash = (hash ^ b as u64).wrapping_mul(0x100000001b3);
            }
            sleep(Duration::from_millis(12));
        }
        body = format!("{version} {size} {hash:016x}");
    }
    let mut count = OpenOptions::new().create(true).read(true).append(true)
        .open(format!("{}/counts", env::var("DATA_DIR").unwrap()))?;
    if count.metadata()?.len() > 0 { count.read_exact(&mut [0u8; 1])?; }
    count.write_all(format!("{} {version}\n", std::process::id()).as_bytes())?;
    let status = if path == "/health" && env::var_os("BAD_HEALTH").is_some() {
        "503 Failed"
    } else { "200 OK" };
    let chunks = match path.as_str() {
        "/slow" => { body = version.repeat(16384); 30 }
        "/ws" => 1200,
        _ => 1,
    };
    write!(stream, "HTTP/1.1 {status}\r\nConnection: close\r\nContent-Length: {}\r\n\r\n",
           chunks * body.len())?;
    for _ in 0..chunks {
        if path == "/ws" && STOP.load(Ordering::Relaxed) { break; }
        stream.write_all(body.as_bytes())?;
        if chunks > 1 { sleep(Duration::from_millis(100)); }
    }
    Ok(())
}

fn main() -> io::Result<()> {
    unsafe { signal(15, terminate); }
    if env::var_os("FAIL_START").is_some() { std::process::exit(42); }
    let version = env::var("VERSION").unwrap_or_else(|_| env::args().nth(1).unwrap());
    sleep(Duration::from_millis(env::var("DELAY_MS").map_or(1000, |s| s.parse().unwrap())));
    let listener = TcpListener::bind(("127.0.0.1", env::var("PORT").unwrap().parse().unwrap()))?;
    listener.set_nonblocking(true)?;
    let mut workers = Vec::new();
    while !STOP.load(Ordering::Relaxed) {
        match listener.accept() {
            Ok((socket, _)) => {
                let v = version.clone();
                workers.push(spawn(move || { let _ = serve(socket, &v); }));
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                workers.retain(|t| !t.is_finished());
                sleep(Duration::from_millis(3));
            }
            Err(e) => return Err(e),
        }
    }
    drop(listener);
    for worker in workers { let _ = worker.join(); }
    Ok(())
}
