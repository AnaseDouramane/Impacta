# Go projects (preview)

Impacta also selects tests for Go modules tested with `go test`. It uses the same
coverage map and the same selection as for Python; what changes is how tests run
and how code is read. Go support has not been measured on a benchmark yet, so treat
its savings as unproven, and its safety as resting on the same rules as Python's.

## Setup

You need Go installed. A directory with a `go.mod` and no `pyproject.toml` is a Go
project, with code and tests anywhere in the module. To change that, put the
settings in `impacta.toml` at the module root:

```toml
language = "go"              # only needed next to a pyproject.toml
source-paths = ["."]         # the default for Go
test-paths = ["."]
always-run = ["integration/smoke_test.go"]
```

Then the usual commands:

```bash
impacta map build            # every test, once, recording its coverage
impacta select               # the tests a change affects
impacta run                  # run them and keep the map up to date
```

Arguments after `--` go to the test binary, so they take the `-test.` prefix:
`impacta run -- -test.short`.

## How it works

**Test ids.** A test is its file and its top-level function:
`cart/cart_test.go::TestTotal`. Subtests run with their parent. Examples with an
`// Output:` comment and fuzz targets (their seed corpus) are tests too.

**The map.** Each package's tests are compiled once with coverage of the whole
module (`go test -c -cover -coverpkg=./...`). The binary then runs once per test,
`-test.run '^TestTotal$'`, each run writing its own profile. One more run with no
test at all records what package initialisation executes (`init` functions); that
runs for every test, so it is kept apart from them. Packages run in parallel, and
the tests of one package one after another, as `go test` does.

**Code outside functions.** Go's coverage only instruments function bodies. Package
level declarations (imports, constants, variables, types) and multi-line signatures
are recorded as code that runs when the package loads: a change there falls back to
the package graph, which selects every test of every package that imports it,
directly or not. A changed signature selects the tests that run the function.

**The package graph.** A small Go helper that ships with Impacta reads every file
with `go/parser`: packages, imports, functions and tests. It uses only the standard
library, so it builds offline with your Go toolchain, once, into your cache.

**Test files.** The test files of one package compile together. An edit inside a
test function runs that test; an edit to anything else in a test file (a helper, a
variable, `TestMain`) runs every test file of the package.

**Rules.** A change to `go.mod` or `go.work` runs every test. `go.sum` changes alone
select nothing: they only record checksums.

## Known issue

Tested with Go 1.24. With Go 1.27, the tests of a package that also has an external
test package (`package cart_test`) were not credited with the lines of that package
they run, in one check of Impacta's own test suite. Until that is explained, prefer
Go 1.24 to 1.26, and check `impacta map build` on your project before relying on it.

## Not yet

- Following package-level changes by name, as Impacta does for Python: a changed
  constant selects every test of the packages that depend on it.
- Build constraints: a file for another platform (`_windows.go`) is in the graph
  but never covered on this one, so a change to it selects nothing here.
- Workspaces (`go.work`) with several modules, and modules below the repository root,
  have not been tried.
- The optional model layer reads Go files like any others, but has not been tried.
