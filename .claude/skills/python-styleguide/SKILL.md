---
name: python-styleguide
description: >-
  Apply the Google Python Style Guide when writing, editing, refactoring, or
  reviewing Python modules, scripts, type stubs, and tests, even when no style
  guide is mentioned. Covers its language rules (lint, imports, exceptions,
  global state, comprehensions, default arguments, truthiness, decorators,
  threading, power features) and style rules (line length, indentation,
  whitespace, strings, logging, resources, TODOs, import order, naming, main,
  docstrings, and type annotations), deferring to the project's configured
  formatter, linter, and type checker. Python source only: not Starlark build
  files, other languages embedded in Python strings, or tool configuration
  such as pyproject.toml.
license: CC-BY-3.0
---

# Google Python style guide

Apply the [Google Python Style
Guide](https://google.github.io/styleguide/pyguide.html) to the Python being
changed: modules, scripts, `.pyi` stubs, and tests. The guide pins no Python
version; its examples are Python 3 with built-in generics such as `list[int]`,
and it recommends `X | None` unions in new code for Python 3.10 and later. It
notes that many teams format with Black or Pyink, and it lets a line pass 80
columns only where that formatter cannot shorten it.

Explicit user instructions, the project's own configuration (formatter, linter
settings, type checker, supported Python versions, framework contracts), and
established local conventions take precedence; the guide itself asks for
consistency with surrounding code, though not as a reason to keep an old style
indefinitely. Do not migrate toolchains, mass-reformat, or rename public APIs
merely to apply the guide; keep style-only cleanup separate from behavior
changes, and explain material deviations. The Google-internal build tooling in
a few examples is not a prerequisite, and `absl` is public but optional.

This skill keeps the guide's split between language rules and style rules.
Read a reference when its condition applies:

-   Read [language rules](references/language-rules.md) when suppressing lint
    warnings or writing or reviewing nested functions, generators, lambdas,
    conditional expressions, properties, decorators, `staticmethod` or
    `classmethod`, threads, power features, or `__future__` imports.
-   Read [style rules](references/style-rules.md) when wrapping brackets or
    long strings, using parentheses or one-line statements, managing
    resources, writing getters and setters, structuring `main()`, or naming
    tests, FFI-facing code, or mathematical code.
-   Read [docstrings and comments](references/docstrings-and-comments.md) when
    writing or reviewing docstrings or block and inline comments.
-   Read [type annotations](references/type-annotations.md) when adding or
    reviewing annotations, which the guide strongly encourages when updating
    code and expects on new or modified public APIs.

## Language rules

-   Run `pylint`; the guide links Google's
    [pylintrc](https://google.github.io/styleguide/pylintrc) and names
    Google-specific warnings with a `g-` prefix. Silence an inappropriate
    warning with a line-level `# pylint: disable=symbolic-name` comment, plus
    a reason when the name does not make it clear.
-   Import only packages and modules: `import x`, or `from x import y` with
    `x` as the package path and `y` as a module name. Do not import individual
    classes, functions, or types, except from `typing`, `collections.abc`, and
    `typing_extensions`.
-   Use `from x import y as z` when two imported modules are named `y`, `y`
    clashes with a top-level name or a common public-API parameter name, `y`
    is inconveniently long, or `y` is too generic in context. Use
    `import y as z` only for a standard abbreviation such as `np`.
-   Do not use relative imports. Import every module by its full package path,
    and do not assume the main program's directory is on `sys.path`.
-   Use built-in exception classes where they fit, such as `ValueError` for a
    violated precondition. Custom exceptions inherit from an existing class,
    end in `Error`, and do not stutter (avoid `foo.FooError`).
-   Do not use `assert` in place of conditionals or to validate preconditions:
    asserts may not run, so the code must still work with them removed. In
    pytest tests, `assert` is expected.
-   Never write a bare `except:` or catch `Exception` or `StandardError`
    unless you re-raise or are creating an isolation point that records and
    suppresses errors, such as a thread's outermost block. Keep `try` bodies
    small so they cannot mask unexpected errors; use `finally` for cleanup.
-   Avoid mutable global state. When it is warranted, give it a leading `_` at
    module or class level, allow outside access only through public functions
    or class methods, and explain the design reason in a comment or a linked
    document. Module-level constants are encouraged.
-   Never use a mutable object as a default argument value; default to `None`
    and build the object in the body, or use an immutable value such as `()`.
    Defaults are evaluated once, when the module loads, so per-call values
    such as `time.time()` or unparsed flag values do not belong there either.
-   Comprehensions and generator expressions are fine for simple cases with
    one `for` clause and at most one filter; otherwise write a loop. Optimize
    for readability, not brevity.
-   Use default iterators and membership operators (`for key in mapping`,
    `for line in file`, `mapping.items()`) rather than `.keys()` or
    `.readlines()`, and never mutate a container while iterating over it.
-   Prefer implicit false (`if seq:`, `if not users:`), with caveats: check
    `None` with `is None` or `is not None`; never compare a boolean to `False`
    with `==` (write `not x and x is not None` to tell `False` from `None`);
    a known integer that is not a `len()` result may be compared with `0`,
    which is often safer; `'0'` is true; and test NumPy arrays with `.size`.

## Style rules

### Layout

-   The maximum line length is 80 characters. Exceptions: long `import`
    statements; URLs, pathnames, and long flags inside comments; long
    module-level string constants without whitespace, such as URLs or paths,
    that would be awkward to split; and pylint disable comments.
-   Never continue a line with a backslash. Use implicit joining inside
    parentheses, brackets, or braces, adding a pair of parentheses if needed.
    Break at the highest syntactic level possible, and when breaking twice,
    break at the same level both times.
-   Docstring summary lines must stay within 80 characters. Any other line may
    exceed 80 only when Black or Pyink cannot bring it under the limit, and
    breaking it by hand is still encouraged where sensible.
-   Indent blocks with 4 spaces, never tabs. Align wrapped elements with the
    opening delimiter, or use a 4-space hanging indent with nothing after the
    opening delimiter on its line.
-   Trailing commas are recommended only when the closing `]`, `)`, or `}` is
    on a later line than the final element, and for one-element tuples. Black
    and Pyink read a trailing comma as a request for one item per line.
-   Use two blank lines between top-level definitions; one between methods and
    between a class docstring and the first method; none directly after a
    `def` line; and single blank lines inside functions where they help.
-   Write one statement per line, without semicolons.

### Whitespace

-   No whitespace just inside parentheses, brackets, or braces, or before a
    comma, semicolon, or colon; one space after those except at line end; no
    space before the bracket that opens a call, index, or slice; and no
    trailing whitespace.
-   Put single spaces around assignment, comparisons (`==`, `<`, `!=`, `in`,
    `not in`, `is`, `is not`, and so on), and Booleans (`and`, `or`, `not`).
    Use judgment for arithmetic operators.
-   Use no spaces around `=` in keyword arguments or unannotated defaults, but
    do use them for an annotated parameter's default: `retries: int = 3`.
-   Do not pad with spaces to align `=`, `:`, `#`, or other tokens vertically
    across lines.

### Strings, logging, and errors

-   Format strings with an f-string, `%`, or `str.format()`, even when every
    part is already a string. A single `+` join is fine; building formatted
    text out of `+` pieces is not.
-   Do not accumulate a string with `+` or `+=` in a loop. Append the pieces
    to a list and `''.join()` them afterwards, or write to an `io.StringIO`.
-   Choose `'` or `"` for a file and use it consistently, switching only to
    avoid escaping a quote. Prefer `"""` for multi-line strings; docstrings
    always use `"""`.
-   For logging functions that take a %-style pattern, pass a string literal
    (never an f-string) as the pattern and the values as separate arguments.
-   Error messages must state the actual condition precisely, make
    interpolated values clearly identifiable, and be easy to search for.

### Imports

-   Put each import on its own line; several symbols from `typing` or
    `collections.abc` may share a line.
-   Place imports at the top of the file, after the module docstring and
    comments and before globals and constants, grouped as: `__future__`
    imports, standard library, third-party packages, then the repository's
    own packages. Sort each group lexicographically, ignoring case, by full
    module path; blank lines between groups are optional.
-   A separate final group for the current top-level package is deprecated;
    treat those imports like the repository's other imports.

### Naming

| Kind | Public | Internal |
| --- | --- | --- |
| Packages | `lower_with_under` | |
| Modules | `lower_with_under` | `_lower_with_under` |
| Classes | `CapWords` | `_CapWords` |
| Exceptions | `CapWords`, ending in `Error` | |
| Functions and methods | `lower_with_under()` | `_lower_with_under()` |
| Global and class constants | `CAPS_WITH_UNDER` | `_CAPS_WITH_UNDER` |
| Global, class, and instance variables | `lower_with_under` | `_lower_with_under` |
| Parameters and local variables | `lower_with_under` | |
| Type aliases | `CapWords` | `_CapWords` |

-   Make names descriptive, in proportion to their scope. Avoid abbreviations
    that are ambiguous or unfamiliar outside the project, and never abbreviate
    by dropping letters within a word.
-   Keep single-character names to counters and iterators (`i`, `j`, `k`,
    `v`), `e` for a caught exception, `f` for a file in `with`, private
    unconstrained type variables (`_T`, `_P`), and established notation from
    a cited paper or algorithm.
-   Avoid dashes in package or module names, `__double_underscore__` names
    (reserved by Python), offensive terms, and names that restate the type,
    such as `id_to_name_dict`.
-   A leading `_` marks internal module or class members. Avoid
    double-underscore name mangling.
-   In CapWords, capitalize a whole acronym, as PEP 8 does in
    `HTTPServerError`. Name module files `lower_with_under.py`; CapWords
    module names are discouraged, and dashes are not allowed.

### Programs, resources, comments, and TODOs

-   Most `.py` files need no shebang. A program's main file starts with
    `#!/usr/bin/env python3` (which supports virtualenvs) or
    `#!/usr/bin/python3`, per PEP 394.
-   Put an executable's behavior in `main()`, called only under
    `if __name__ == '__main__':`, so that importing the module does not run
    the program.
-   Prefer small, focused functions. There is no hard limit, but a function
    over about 40 lines deserves a look at whether it splits cleanly.
-   Close files, sockets, database connections, and similar resources
    explicitly, preferably with `with`, rather than relying on garbage
    collection.
-   Every file carries license boilerplate for the project's license and a
    module docstring, its first statement, describing contents and usage.
    Write docstrings with `"""` and a summary line of at most 80 characters
    ending in `.`, `?`, or `!`. Functions that are public API, nontrivial in
    size, or non-obvious need docstrings.
-   Comment tricky code before it, and non-obvious lines at their end, at
    least two spaces after the code, with `#` and at least one space. Explain
    intent; never narrate what the code does.
-   Write TODOs as `# TODO(link): explanation`, where the link leads to the
    context, ideally a bug. The older `# TODO: link - explanation` form is
    discouraged in new code; avoid naming a person or team as the context. A
    TODO about future work names a specific date or event.

## Check the change

Run the project's configured formatter, linter, and type checker, then the
tests relevant to the change. If the project configures none, the guide points
to pylint with Google's pylintrc, the Black or Pyink formatter, and a type
checker such as pyrefly; treat these as options, and do not add tooling or
configuration solely for this skill. Passing format and lint checks does not
prove correctness, so run tests for behavior changes and inspect the final
diff for unrelated reformatting. For a review-only request, report each
finding with its location, the rule, and a minimal fix, without editing files.

## Source and attribution

Adapted and condensed from the [Google Python Style
Guide](https://google.github.io/styleguide/pyguide.html), checked on 2026-11-03
at commit `ab89e73` of the gh-pages branch of
[google/styleguide](https://github.com/google/styleguide). This skill
condenses and reorganizes the guide and adds application guidance; it is not
an official Google publication. Google's guides are licensed under [CC BY
3.0](https://creativecommons.org/licenses/by/3.0/), and their code samples
under [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0).
