# Python style rules: further detail

Condensed from the style rules (section 3) of the [Google Python Style
Guide](https://google.github.io/styleguide/pyguide.html), checked on
2026-11-03. It covers the formatting, resource, accessor, naming, and `main()`
details that the [skill entrypoint](../SKILL.md) summarizes briefly or leaves
out. Docstrings and type annotations are not covered here.

Contents:

-   [Wrapping and brackets](#wrapping-and-brackets)
-   [Parentheses and statements](#parentheses-and-statements)
-   [Strings](#strings)
-   [Files, sockets, and other resources](#files-sockets-and-other-resources)
-   [Getters and setters](#getters-and-setters)
-   [Naming details](#naming-details)
-   [Mathematical notation](#mathematical-notation)
-   [Main and top-level code](#main-and-top-level-code)
-   [Function length](#function-length)

## Wrapping and brackets

-   Wrap a long string literal as adjacent literals inside parentheses. A
    backslash that escapes a newline inside a string literal is allowed; the
    ban is on backslash line continuation of code.
-   In comments, put a long URL on a line of its own instead of splitting it.
-   A closing bracket either ends the line of the last element or sits on its
    own line, indented like the line that holds the opening bracket.
-   With a hanging indent, nothing follows the opening bracket on its line,
    and continuation lines are indented 4 spaces; a 2-space hanging indent is
    wrong.
-   A dictionary value wrapped onto the line after its key gets a further
    hanging indent rather than starting at the key's column.

## Parentheses and statements

-   Parentheses around tuples are optional, and they make a one-element tuple
    easier to see. Do not wrap return values or `if` and `while` conditions in
    parentheses unless they continue a line or form a tuple; `if (x):` and
    `not(x)` are wrong.
-   A test and its body may share one line only if the whole statement fits
    on that line and there is no `else`. Never do this with `try` or
    `except`, since both cannot fit on one line.

## Strings

-   A project may use `'''` for multi-line strings other than docstrings only
    if it also uses `'` for ordinary strings.
-   Multi-line string literals do not follow the code's indentation. To avoid
    embedding extra leading spaces, use implicitly concatenated single-line
    strings or `textwrap.dedent()`. A backslash after the opening quotes of a
    dedented string escapes a newline and is not a continuation.

## Files, sockets, and other resources

-   The closing rule covers any stateful resource: files, sockets, database
    connections and other objects that use sockets internally, `mmap`
    mappings, h5py `File` objects, and matplotlib figure windows.
-   Leaving resources open wastes limited handles such as file descriptors,
    can block moving, deleting, or unmounting files, and lets code read or
    write after a logical close; closed resources raise errors that expose
    such bugs sooner.
-   Do not tie cleanup to object destruction. Implementations make no promise
    about when `__del__` runs, and stray references from globals or
    tracebacks can keep an object alive longer than intended.
-   Prefer the `with` statement. Wrap objects that lack context-manager
    support in `contextlib.closing()`. When context-based management is
    infeasible, document clearly how the resource's lifetime is managed.

## Getters and setters

-   Use getter and setter functions when they play a meaningful role: getting
    or setting is complex or costly, now or plausibly later, or setting
    invalidates or rebuilds state. The call itself signals that real work may
    happen.
-   When accessors would only read and write an internal attribute, make the
    attribute public instead. A property may suit simple logic, or the code
    can be refactored so it needs no accessors.
-   Name accessors like other functions, such as `get_foo()` and `set_foo()`.
-   If callers previously reached the value through a property, keep the new
    accessor functions separate from that property. Old access should fail
    visibly so callers notice the change in cost.

## Naming details

-   Scale descriptiveness with visibility: a one-letter name can suit a
    five-line block but is too vague across several nested scopes.
-   A leading `_` gives some protection, since linters flag access to
    protected members; unit tests may still use the protected constants of
    the module under test.
-   Double leading underscores trigger name mangling. The guide discourages
    them because they hurt readability and testability without making
    anything truly private.
-   Group related classes and top-level functions in the same module; there
    is no one-class-per-module rule. Avoid CapWords module names, which
    get confusing when a module is named after its class.
-   New unit test files use PEP 8 method names such as
    `test_<method_under_test>_<state>`. Modules that follow legacy CapWords
    function names may use underscores to separate the logical parts of a test
    name, as in `test<MethodUnderTest>_<state>`.
-   Code closely tied to a codebase outside Python, for instance through a
    foreign function interface to C++, may follow that codebase's naming for
    consistency.
-   Filenames end in `.py` and contain no dashes, so that they can be imported
    and unit tested. For a command without the extension, add a symbolic link
    or a small bash wrapper that runs the `.py` file with `exec`.

## Mathematical notation

-   In mathematically heavy code, prefer short names that follow the notation
    of a reference paper or algorithm, even where the naming rules would
    otherwise reject them.
-   Say where the notation comes from, ideally with a link to the paper, in a
    comment or docstring; when that source is unavailable, explain the
    notation directly.
-   Keep descriptive PEP 8 names on public APIs, which are often read out of
    context.
-   Silence `invalid-name` narrowly: an end-of-line directive on each of a few
    variables, or one directive at the start of a block for many.

## Main and top-level code

-   `pydoc` and unit tests import modules, so an executable keeps its logic in
    `main()` and runs it only after checking `if __name__ == '__main__':`.
-   With absl, give `main` an `argv` parameter and call `app.run(main)`;
    otherwise call `main()` directly.
-   All top-level code runs on import. Do not call functions, create objects,
    or do other work there that should not happen when the file is imported
    or read by `pydoc`.

## Function length

-   There is no hard limit, but past about 40 lines consider whether the
    function can be split without harming the program's structure; long
    functions make later changes error-prone.
-   When an existing long function is hard to modify or debug, or part of it
    is needed elsewhere, consider breaking it into smaller pieces.

This reference is a condensed adaptation of Google's guide under [CC BY
3.0](https://creativecommons.org/licenses/by/3.0/); see the source attribution
in the skill entrypoint.
