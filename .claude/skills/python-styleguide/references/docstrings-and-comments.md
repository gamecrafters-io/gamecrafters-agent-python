# Python docstrings and comments

Condensed from the comments and docstrings section (3.8) of the [Google Python
Style Guide](https://google.github.io/styleguide/pyguide.html), checked on
2026-11-03. It expands the short summary in the [skill
entrypoint](../SKILL.md).

Contents:

-   [Docstring layout](#docstring-layout)
-   [Modules and tests](#modules-and-tests)
-   [Functions and methods](#functions-and-methods)
-   [Overridden methods](#overridden-methods)
-   [Classes](#classes)
-   [Block and inline comments](#block-and-inline-comments)

## Docstring layout

-   A docstring is the first statement of a package, module, class, or
    function. Always write it with `"""` (PEP 257); tools such as `pydoc` read
    it through `__doc__`.
-   The summary is one physical line of at most 80 characters, ending in a
    period, question mark, or exclamation point.
-   More text is encouraged. It follows a blank line and starts at the same
    column as the opening quotes of the first line.

## Modules and tests

-   Every file carries license boilerplate chosen for the project's license,
    such as Apache 2.0, BSD, LGPL, or GPL.
-   A module docstring opens with a one-line summary, then a blank line and a
    general account of what the module or program does. It may also briefly
    describe exported classes and functions or show typical usage.
-   Test modules need no module docstring. Subclasses of `unittest.TestCase`
    need no class docstring, and their `test_` methods need no method
    docstrings.
-   Omit test docstrings that only restate the class or method name. Add one
    when it says something new, such as how to run the test, why the setup is
    unusual, or which external dependency it relies on.

## Functions and methods

-   Here "function" covers methods, generators, and properties. A docstring is
    mandatory when the function is part of the public API, has nontrivial
    size, or has non-obvious logic.
-   Give callers enough to write a call without reading the body: the calling
    syntax and semantics, plus implementation details only where they matter
    to callers, such as mutating an argument. Put other subtle implementation
    details in comments beside the code.
-   A descriptive summary ("Returns the cached value.") and an imperative one
    ("Return the cached value.") are both fine, but keep one style within a
    file. A `@property` docstring reads like an attribute's description ("The
    cache directory."), not like a call that returns it.
-   Each section starts with a heading line ending in a colon. Its contents
    are indented under the heading by two or four spaces, consistently within
    the file. Sections may be omitted when the name and signature are
    informative enough for a one-line docstring.
-   `Args:` lists each parameter by name, then a colon and a space or a
    newline, then the description. A description too long for one line gets
    a hanging indent 2 or 4 spaces deeper than the name, matching the file.
    Give required types only where the code has no annotation, and list
    variadic parameters with their stars, as `*args` and `**kwargs`.
-   `Returns:` (or `Yields:` for generators) describes the value's meaning and
    any type detail the annotation lacks. It is not needed when the function
    returns only `None`, and may be omitted when the docstring begins with
    "Return", "Returns", "Yield", or "Yields" and that sentence fully
    describes the value.
-   Describe a returned tuple as one value, such as "A tuple (rows, errors),
    where ...", not as several named return values in the older NumPy style.
    The names used need not match variables in the body. For a generator,
    document the object that `next()` produces, not the generator itself.
-   `Raises:` lists the exceptions that are part of the interface, formatted
    like `Args:`. Do not document exceptions raised only when the caller
    violates the documented API, which would make that misuse part of the
    API.
-   A decorated function's docstring describes its behavior after the
    decorator is applied, since that is what callers see.

A minimal example in this format:

```python
def load_scores(path: str, strict: bool = False) -> dict[str, float]:
    """Loads player scores from a CSV file.

    Args:
      path: Location of the CSV file.
      strict: If True, reject rows with a missing score instead of skipping
        them.

    Returns:
      A mapping from player name to score.

    Raises:
      OSError: The file could not be read.
    """
```

## Overridden methods

-   A method explicitly decorated with `@override` (from `typing`) needs no
    docstring, unless it materially refines the base method's contract or
    needs extra details, such as additional side effects. In that case its
    docstring documents at least those differences.
-   Do not add a trivial docstring such as "See base class." to an `@override`
    method; the decorator already points readers to the base class.
-   An overriding method without `@override` needs its own docstring.

## Classes

-   Put a docstring below the class line. Its one-line summary says what an
    instance represents, without repeating that it is a class.
-   An exception class's summary says what the exception represents, not the
    situation in which it is raised.
-   Document public attributes, other than properties, in an `Attributes:`
    section formatted like a function's `Args:`.
-   For a decorated class, describe its behavior after decoration.

## Block and inline comments

-   Comment the tricky parts of the code: if you would have to explain it in
    code review, comment it now. Precede a complicated operation with a few
    lines of comments, and give a non-obvious line an end-of-line comment.
-   Start end-of-line comments at least two spaces after the code, with `#`
    followed by at least one space.
-   Never describe what the code plainly does. Assume the reader knows Python
    better than you do, though not what you are trying to achieve.
-   Write comments as readable prose with correct capitalization, spelling,
    and punctuation; complete sentences often read best. Short end-of-line
    comments may be less formal, but keep a consistent style.
-   A comment just above a function, class, or method definition is fine, but
    consider whether it would serve better in the docstring.

This reference is a condensed adaptation of Google's guide under [CC BY
3.0](https://creativecommons.org/licenses/by/3.0/); see the source attribution
in the skill entrypoint.
