//! What a client was told is there after the process was killed: the real
//! binary, real files, and `SIGKILL`, with nobody given time to save.

#![cfg(unix)]

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicI64, Ordering};

use serde_json::{Value, json};

struct Server {
    process: Child,
    /// Who asks: the player, once there is one.
    api_key: String,
    port: u16,
}

impl Server {
    fn start(dir: &Path) -> Self {
        let mut process = Command::new(env!("CARGO_BIN_EXE_fehu-economy"))
            .env_clear()
            .env("FEHU_BIND", "127.0.0.1:0")
            .env("FEHU_STATE_FILE", dir.join("market.json"))
            // Never while the test runs: only the journal keeps what happens.
            .env("FEHU_SAVE_SECS", "86400")
            .env("FEHU_HISTORY_DAYS", "0")
            .env("FEHU_WARMUP_HOURS", "0")
            .env("FEHU_RATE_PER_SEC", "0")
            .env("RUST_LOG", "fehu_economy=info")
            .env("NO_COLOR", "1")
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()
            .unwrap();
        let mut log = BufReader::new(process.stdout.take().unwrap());
        let port = loop {
            let mut line = String::new();
            assert!(log.read_line(&mut line).unwrap() > 0, "it did not start");
            if let Some((_, rest)) = line.split_once("http://localhost:") {
                let port = rest.split_whitespace().next().unwrap();
                break port.parse().unwrap();
            }
        };
        // Keep reading, or the server blocks on a full pipe.
        std::thread::spawn(move || std::io::copy(&mut log, &mut std::io::sink()));
        Self {
            process,
            port,
            api_key: String::new(),
        }
    }

    fn call(&self, method: &str, path: &str, key: Option<&str>, body: &Value) -> Option<Value> {
        let mut stream = TcpStream::connect(("127.0.0.1", self.port)).ok()?;
        let body = body.to_string();
        let key = key.map_or(String::new(), |k| format!("Idempotency-Key: {k}\r\n"));
        write!(
            stream,
            "{method} {path} HTTP/1.0\r\nContent-Type: application/json\r\n{key}\
             X-Api-Key: {}\r\nContent-Length: {}\r\n\r\n{body}",
            self.api_key,
            body.len()
        )
        .ok()?;
        let mut answer = String::new();
        stream.read_to_string(&mut answer).ok()?;
        let (head, body) = answer.split_once("\r\n\r\n")?;
        assert!(head.contains(" 20"), "{method} {path}: {answer}");
        serde_json::from_str(body).ok()
    }

    fn balance(&self, account: u64) -> i64 {
        let path = format!("/api/accounts/{account}");
        let account = self.call("GET", &path, None, &Value::Null).unwrap();
        account["balance_cents"].as_i64().unwrap()
    }

    fn kill(mut self) {
        self.process.kill().unwrap();
        self.process.wait().unwrap();
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.process.kill();
        let _ = self.process.wait();
    }
}

struct Dir(PathBuf);

impl Drop for Dir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn every_answered_deposit_survives_being_killed() {
    let dir = Dir(std::env::temp_dir().join(format!("fehu-crash-{}", std::process::id())));
    std::fs::create_dir_all(&dir.0).unwrap();

    // The first start is the interesting one: nothing was ever saved.
    let mut server = Server::start(&dir.0);
    let user = json!({ "name": "kim" });
    let user = server.call("POST", "/api/users", None, &user).unwrap();
    let api_key = user["api_key"].as_str().unwrap().to_string();
    server.api_key.clone_from(&api_key);
    let path = format!("/api/users/{}/accounts", user["id"]);
    let account = server
        .call("POST", &path, None, &json!({ "name": "purse" }))
        .unwrap();
    let account = account["id"].as_u64().unwrap();
    let mut known = server.balance(account);

    for round in 0..3 {
        // Eight at a time, so that flushes are shared.
        let answered = AtomicI64::new(0);
        let port = server.port;
        std::thread::scope(|s| {
            for worker in 0..8 {
                let (server, answered) = (&server, &answered);
                s.spawn(move || {
                    for n in 0.. {
                        let key = format!("{round}-{worker}-{n}");
                        let path = format!("/api/accounts/{account}/deposit");
                        let one = json!({ "amount_cents": 1 });
                        if server.call("POST", &path, Some(&key), &one).is_none() {
                            return;
                        }
                        answered.fetch_add(1, Ordering::SeqCst);
                    }
                });
            }
            std::thread::sleep(std::time::Duration::from_millis(400));
            let pid = server.process.id().to_string();
            Command::new("kill").args(["-9", &pid]).status().unwrap();
        });
        server.kill();
        let answered = answered.into_inner();
        assert!(answered > 0, "nothing was answered on port {port}");

        if round == 1 {
            // Stopped in the middle of a line, as a power cut would.
            let path = dir.0.join("market.json.journal");
            let mut file = std::fs::OpenOptions::new().append(true).open(path).unwrap();
            file.write_all(b"{\"seq\":99999,\"princ").unwrap();
        }
        server = Server::start(&dir.0);
        server.api_key.clone_from(&api_key);
        let now = server.balance(account);
        // The eight that got no answer may have landed or not.
        assert!(
            (known + answered..=known + answered + 8).contains(&now),
            "round {round}: {known} and {answered} answered, but {now} after the kill"
        );
        known = now;
    }
}
