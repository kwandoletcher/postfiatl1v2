"""Make the 29 binding clauses of the export-proof verifier switchable, then run the tests on each weakening.
Usage: weaken.py patch CHECKOUT      rewrite lib.rs so the variable WEAKEN picks one weakening
       weaken.py run BINARY OUTPUT   run the binding tests once for each weakening
A clause can be removed ("364:off"), or `!=` can become `<` or `>` ("364:<") where it compares numbers.
The route ID can be compared by length or by prefix only."""
import os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
CLAUSES = [305, 306, 307, 309, 316, *range(356, 380)]
NUMBERS = [309, 357, 358, 364, 365, 366, 367, 373, 374, 375]
HELPERS = '''
fn weakening() -> String { std::env::var("WEAKEN").unwrap_or_default() }
fn kept(line: &str) -> bool { weakening() != format!("{line}:off") }
fn differs<T: PartialOrd>(line: &str, a: &T, b: &T) -> bool {
    let w = weakening();
    if w == format!("{line}:<") { a < b } else if w == format!("{line}:>") { a > b } else { a != b }
}
fn route_differs(a: &str, b: &str) -> bool {
    match weakening().as_str() { "316:len" => a.len() != b.len(), "316:prefix" => !a.starts_with(b), _ => a != b }
}
'''
def patch(root):
    path = f"{root}/crates/pftl_uniswap_proofs/src/lib.rs"
    lines = open(path).read().split("\n")
    for n in CLAUSES:
        head, clause = re.match(r"^(\s*(?:if |\|\| ))(.*)$", lines[n - 1]).groups()
        if n == 307:  # the only clause on two lines
            clause, lines[307] = clause + " " + lines[307].strip(), ""
        if n in NUMBERS:
            a, b = clause.split(" != ")
            clause = f'crate::differs("{n}", &({a}), &({b}))'
        elif n == 316:
            a, b = clause.split(" != ")
            clause = f"crate::route_differs({a}.as_str(), {b}.as_str())"
        lines[n - 1] = f'{head}(crate::kept("{n}") && ({clause}))'
    open(path, "w").write("\n".join(lines) + HELPERS)
def run(binary, output):
    cases = ["none", *(f"{n}:off" for n in CLAUSES), *(f"{n}:{s}" for n in NUMBERS for s in "<>"), "316:len", "316:prefix"]
    def one(case):
        text = subprocess.run([binary, "tests::bindings::"], env={**os.environ, "WEAKEN": case}, capture_output=True, text=True).stdout
        passed, failed = re.search(r"(\d+) passed; (\d+) failed", text).groups()
        assert int(passed) + int(failed) == 30
        names = re.findall(r"^test tests::bindings::(\S+) \.\.\. FAILED", text, re.M)
        return f"{case} {'unnoticed' if failed == '0' else 'caught by ' + ' '.join(names)}"
    with ThreadPoolExecutor(2) as pool, open(output, "w") as out:
        for line in pool.map(one, cases):
            print(line, file=out, flush=True)
            print(line, flush=True)
patch(sys.argv[2]) if sys.argv[1] == "patch" else run(*sys.argv[2:])
