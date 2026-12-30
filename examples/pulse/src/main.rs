//! A minimal loopback-only health endpoint for local monitoring.
use std::io::{Read, Write};
use std::net::{Ipv4Addr, TcpListener, TcpStream};
use std::time::{Duration, Instant};

fn reply(mut conn: TcpStream, start: Instant) -> std::io::Result<()> {
    conn.set_read_timeout(Some(Duration::from_secs(2)))?;
    conn.set_write_timeout(Some(Duration::from_secs(2)))?;
    let mut request = [0; 4096];
    let mut n = 0;
    while n < request.len() && !request[..n].windows(4).any(|s| s == b"\r\n\r\n") {
        let read = conn.read(&mut request[n..])?;
        if read == 0 { return Ok(()); }
        n += read;
    }
    let body = format!(r#"{{"ok":true,"uptime_seconds":{}}}"#, start.elapsed().as_secs());
    write!(conn, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", body.len(), body)
}

fn main() -> std::io::Result<()> {
    let start = Instant::now();
    let port: u16 = std::env::var("PORT").expect("PORT").parse().expect("invalid port");
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, port))?;
    for conn in listener.incoming().flatten() {
        let _ = reply(conn, start);
    }
    Ok(())
}
