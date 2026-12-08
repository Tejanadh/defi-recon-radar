use radar_filters::{analyze, Request};
use std::io::{self, Read};

fn main() {
    let mut raw = String::new();
    if io::stdin().read_to_string(&mut raw).is_err() {
        eprintln!("radar-filters: failed to read stdin");
        std::process::exit(2);
    }
    let req: Request = match serde_json::from_str(&raw) {
        Ok(req) => req,
        Err(err) => {
            eprintln!("radar-filters: {err}");
            std::process::exit(2);
        }
    };
    let out = analyze(&req);
    println!("{}", serde_json::to_string(&out).expect("serialize"));
}
