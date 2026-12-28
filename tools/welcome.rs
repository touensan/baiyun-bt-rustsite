// The bundled sample is a real, self-contained HTTP service. No shell or file serving.
use std::{env, io::{Read, Write}, net::{Ipv4Addr, TcpListener, TcpStream}, time::Duration};

const PAGE: &str = r#"<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Rust 站点已就绪</title>
<style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f8f6;
font:16px/1.8 system-ui,"Microsoft YaHei",sans-serif;color:#172d28}
main{width:min(540px,90%);background:#fff;border:1px solid #dfe9e5;padding:clamp(24px,6vw,48px);border-radius:16px}
svg{display:block}h1{font-size:clamp(25px,5vw,32px);line-height:1.35;margin:26px 0 14px}
p{margin:0;color:#51655f}footer{margin-top:30px;border-top:1px solid #e6eeea;padding-top:20px;font-size:14px;color:#087e61}
</style><main><svg width="48" height="48" viewBox="0 0 48 48" aria-hidden="true">
<circle cx="24" cy="24" r="24" fill="seagreen"/><path d="m13 24 7 7 15-15" fill="none" stroke="white" stroke-width="4"/></svg>
<h1>Rust 站点已就绪</h1><p>你正在访问一个运行中的 Rust 网站。请回到宝塔「Rust 站点管理」，选择「发布新版」上传自己的网站。</p>
<footer>白云运维 · Rust 站点管理</footer></main></html>"#;

fn respond(mut stream: TcpStream) -> std::io::Result<()> {
    let timeout = Some(Duration::from_secs(2));
    stream.set_read_timeout(timeout)?;
    stream.set_write_timeout(timeout)?;
    let mut buffer = [0; 4096];
    let mut n = 0;
    while n < buffer.len() {
        let count = stream.read(&mut buffer[n..])?;
        if count == 0 { return Ok(()); }
        n += count;
        if buffer[..n].windows(4).any(|b| b == b"\r\n\r\n") { break; }
    }
    let line = String::from_utf8_lossy(&buffer[..n]);
    let mut req = line.split_whitespace();
    let method = req.next().unwrap_or("");
    let path = req.next().unwrap_or("").split('?').next().unwrap_or("");
    let (status, body) = match (method, path) {
        ("GET" | "HEAD", "/") => ("200 OK", PAGE),
        ("GET" | "HEAD", "/health") => ("200 OK", "ok"),
        _ => ("404 Not Found", "Not found"),
    };
    write!(stream, "HTTP/1.1 {}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n", status, body.len())?;
    if method != "HEAD" { stream.write_all(body.as_bytes())?; }
    Ok(())
}

fn main() -> std::io::Result<()> {
    let port: u16 = env::var("PORT").expect("PORT").parse().expect("Invalid port");
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, port))?;
    println!("欢迎站已启动，正在本机端口 {port} 提供服务");
    for stream in listener.incoming().flatten() { let _ = respond(stream); }
    Ok(())
}
