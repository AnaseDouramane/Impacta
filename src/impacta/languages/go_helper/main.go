// Command impacta-go tells Impacta what a Go module holds: its packages, what
// each file imports, where its functions and declarations sit, and which tests
// it defines. It uses only the standard library, so it builds offline.
//
//	impacta-go module <root>   one JSON object for every .go file under root
//	impacta-go file <name>     one JSON object for the source read from stdin, as file <name>
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

// Span is an inclusive range of lines.
type Span [2]int

// Func is a top-level function or method.
type Func struct {
	Name      string `json:"name"`
	Signature Span   `json:"signature"` // from "func" to the opening brace
	Body      Span   `json:"body"`      // from the opening brace to the closing one
	Test      bool   `json:"test"`      // run by "go test" as a test of its own
}

// File is what Impacta needs from one Go file.
type File struct {
	Package string   `json:"package"`
	Imports []string `json:"imports"`
	Funcs   []Func   `json:"funcs"`
	Decls   []Span   `json:"decls"` // imports, constants, variables and types
	Error   string   `json:"error,omitempty"`
}

// Module is every Go file under a module root.
type Module struct {
	Path  string          `json:"path"` // the module path from go.mod
	Files map[string]File `json:"files"`
}

func main() {
	if len(os.Args) < 2 {
		fail("usage: impacta-go module <root> | impacta-go file <name>")
	}
	var out any
	switch os.Args[1] {
	case "module":
		if len(os.Args) != 3 {
			fail("usage: impacta-go module <root>")
		}
		out = readModule(os.Args[2])
	case "file":
		if len(os.Args) != 3 {
			fail("usage: impacta-go file <name>")
		}
		source, err := io.ReadAll(os.Stdin)
		if err != nil {
			fail(err.Error())
		}
		out = parseFile(os.Args[2], source)
	default:
		fail("unknown command " + os.Args[1])
	}
	writer := bufio.NewWriter(os.Stdout)
	defer writer.Flush()
	if err := json.NewEncoder(writer).Encode(out); err != nil {
		fail(err.Error())
	}
}

func fail(message string) {
	fmt.Fprintln(os.Stderr, message)
	os.Exit(2)
}

func readModule(root string) Module {
	module := Module{Path: modulePath(root), Files: map[string]File{}}
	filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		name := entry.Name()
		if entry.IsDir() {
			// The go tool ignores these directories, and a nested go.mod starts another module.
			if path != root && (name == "vendor" || name == "testdata" ||
				strings.HasPrefix(name, ".") || strings.HasPrefix(name, "_") ||
				exists(filepath.Join(path, "go.mod"))) {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(name, ".go") || strings.HasPrefix(name, ".") || strings.HasPrefix(name, "_") {
			return nil
		}
		relative, err := filepath.Rel(root, path)
		if err != nil {
			return nil
		}
		source, err := os.ReadFile(path)
		if err != nil {
			return nil
		}
		module.Files[filepath.ToSlash(relative)] = parseFile(path, source)
		return nil
	})
	return module
}

func exists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

// modulePath reads the module directive of root/go.mod.
func modulePath(root string) string {
	data, err := os.ReadFile(filepath.Join(root, "go.mod"))
	if err != nil {
		return ""
	}
	for _, line := range strings.Split(string(data), "\n") {
		fields := strings.Fields(strings.TrimSpace(line))
		if len(fields) >= 2 && fields[0] == "module" {
			if unquoted, err := strconv.Unquote(fields[1]); err == nil {
				return unquoted
			}
			return fields[1]
		}
	}
	return ""
}

func parseFile(name string, source []byte) File {
	files := token.NewFileSet()
	tree, err := parser.ParseFile(files, name, source, parser.SkipObjectResolution|parser.ParseComments)
	result := File{Imports: []string{}, Funcs: []Func{}, Decls: []Span{}}
	if err != nil {
		result.Error = err.Error()
	}
	if tree == nil {
		return result
	}
	line := func(pos token.Pos) int { return files.Position(pos).Line }
	result.Package = tree.Name.Name
	for _, spec := range tree.Imports {
		if path, err := strconv.Unquote(spec.Path.Value); err == nil {
			result.Imports = append(result.Imports, path)
		}
	}
	isTestFile := strings.HasSuffix(name, "_test.go")
	for _, decl := range tree.Decls {
		switch decl := decl.(type) {
		case *ast.FuncDecl:
			if decl.Body == nil {
				result.Decls = append(result.Decls, Span{line(decl.Pos()), line(decl.End())})
				continue
			}
			open := line(decl.Body.Lbrace)
			result.Funcs = append(result.Funcs, Func{
				Name:      funcName(decl),
				Signature: Span{line(decl.Type.Pos()), open},
				Body:      Span{open, line(decl.Body.Rbrace)},
				Test:      isTestFile && decl.Recv == nil && isTest(decl, tree.Comments),
			})
		case *ast.GenDecl:
			result.Decls = append(result.Decls, Span{line(decl.Pos()), line(decl.End())})
		}
	}
	sort.Slice(result.Funcs, func(i, j int) bool { return result.Funcs[i].Body[0] < result.Funcs[j].Body[0] })
	return result
}

func funcName(decl *ast.FuncDecl) string {
	if decl.Recv == nil || len(decl.Recv.List) == 0 {
		return decl.Name.Name
	}
	receiver := decl.Recv.List[0].Type
	for {
		switch typed := receiver.(type) {
		case *ast.StarExpr:
			receiver = typed.X
			continue
		case *ast.IndexExpr:
			receiver = typed.X
			continue
		case *ast.IndexListExpr:
			receiver = typed.X
			continue
		case *ast.Ident:
			return typed.Name + "." + decl.Name.Name
		}
		return decl.Name.Name
	}
}

// isTest says whether "go test" runs the function: TestXxx(*testing.T) and
// FuzzXxx(*testing.F) always, ExampleXxx() only with an output comment.
func isTest(decl *ast.FuncDecl, comments []*ast.CommentGroup) bool {
	name := decl.Name.Name
	params := decl.Type.Params.List
	switch {
	case hasPrefix(name, "Test"):
		return len(params) == 1 && isPointerTo(params[0].Type, "T")
	case hasPrefix(name, "Fuzz"):
		return len(params) == 1 && isPointerTo(params[0].Type, "F")
	case hasPrefix(name, "Example"):
		return len(params) == 0 && hasOutput(decl, comments)
	}
	return false
}

// hasPrefix follows the go tool: the name is the prefix alone, or the prefix
// followed by something that does not start with a lower-case letter.
func hasPrefix(name, prefix string) bool {
	if !strings.HasPrefix(name, prefix) {
		return false
	}
	rest := name[len(prefix):]
	return rest == "" || !(rest[0] >= 'a' && rest[0] <= 'z')
}

func isPointerTo(expr ast.Expr, name string) bool {
	star, ok := expr.(*ast.StarExpr)
	if !ok {
		return false
	}
	selector, ok := star.X.(*ast.SelectorExpr)
	return ok && selector.Sel.Name == name
}

func hasOutput(decl *ast.FuncDecl, comments []*ast.CommentGroup) bool {
	for _, group := range comments {
		if group.Pos() < decl.Body.Lbrace || group.End() > decl.Body.Rbrace {
			continue
		}
		text := strings.TrimSpace(group.Text())
		if strings.HasPrefix(text, "Output:") || strings.HasPrefix(text, "Unordered output:") {
			return true
		}
	}
	return false
}
