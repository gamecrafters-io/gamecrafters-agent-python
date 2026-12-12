# Python language rules: further detail

Condensed from the language rules (section 2) of the [Google Python Style
Guide](https://google.github.io/styleguide/pyguide.html), checked on
2026-11-03. It covers the language rules that the [skill
entrypoint](../SKILL.md) summarizes briefly or leaves out.

Contents:

-   [Lint suppressions](#lint-suppressions)
-   [Nested functions and scoping](#nested-functions-and-scoping)
-   [Generators, lambdas, and conditional
    expressions](#generators-lambdas-and-conditional-expressions)
-   [Properties](#properties)
-   [Decorators, staticmethod, and
    classmethod](#decorators-staticmethod-and-classmethod)
-   [Threading](#threading)
-   [Power features](#power-features)
-   [Future imports](#future-imports)

## Lint suppressions

-   Identify each suppressed check by its symbolic name in a line-level
    comment, so suppressions stay searchable and easy to revisit.
    `pylint --list-msgs` lists the names, and `pylint --help-msg=NAME`
    explains one. Use `pylint: disable`, not the deprecated `disable-msg`.
-   For an unused argument, prefer `del name` at the start of the function
    with a short comment saying why, such as `# Unused.`. Naming the
    parameter `_` or `unused_...`, or assigning it to `_`, is allowed but no
    longer encouraged: renaming breaks callers that pass it by keyword, and
    none of these forms proves the value is unused.

## Nested functions and scoping

-   Nested functions and classes are fine when they capture a local value
    besides `self` or `cls`, and inner classes are fine. Do not nest a function
    only to hide it from module users; give it a module-level `_` name so
    tests can still reach it.
-   Lexical scoping is allowed, but an assignment anywhere in a block makes
    that name local to the whole block, even before the assignment. A loop
    variable can therefore change what an inner function sees.

## Generators, lambdas, and conditional expressions

-   Generators are fine. Document them with `Yields:` rather than `Returns:`.
    When a generator holds an expensive resource, force its cleanup, for
    example by wrapping it in a context manager (see PEP 533).
-   Lambdas suit one-liners. If the body spans several lines or runs past
    roughly 60 to 80 characters, define a nested function instead. Prefer
    generator expressions to `map()` or `filter()` with a lambda, and use the
    `operator` module (such as `operator.mul`) instead of a lambda that only
    applies an operator.
-   Conditional expressions are for simple cases: the value, the condition,
    and the alternative must each fit on one line. When one must wrap, begin
    the new lines at `if` and `else` rather than leaving `else` at the end of
    a line. Use a full `if` statement once it gets more complicated.

## Properties

-   Use a property only to control access or to compute a trivially derived
    value, and only when access stays cheap, straightforward, and
    unsurprising, like plain attribute access.
-   A property that merely gets and sets an internal attribute is not
    allowed; make the attribute public instead.
-   Create properties with the `@property` decorator; a hand-written property
    descriptor counts as a power feature.
-   Do not implement with a property any computation that a subclass may want
    to override or extend.

## Decorators, staticmethod, and classmethod

-   Use a decorator only when it brings a clear advantage. Decorators follow
    the same import and naming rules as functions, their docstrings say that
    they are decorators, and they get unit tests.
-   Decorators run when the decorated object is defined, which for
    module-level code means at import time. Keep external dependencies such
    as files, sockets, and database connections out of them, and make a
    decorator called with valid arguments succeed in all cases as far as
    possible.
-   Do not use `staticmethod` unless integrating with an existing library's
    API requires it; define a function at module level.
-   Reserve `classmethod` for named constructors and for routines tied to the
    class that must change required global state, for example a cache shared
    by the whole process.

## Threading

-   Do not rely on built-in types being atomic. Operations such as dictionary
    updates can lose atomicity when `__hash__` or `__eq__` is implemented in
    Python, and plain variable assignment is not guaranteed atomic either.
-   Pass data between threads with `queue.Queue`. Otherwise use the
    `threading` module's locking primitives, preferring condition variables
    (`threading.Condition`) to lower-level locks.

## Power features

-   Avoid them. Examples include custom metaclasses, import hacks, access to
    bytecode, compiling code on the fly, dynamic inheritance, reparenting
    objects, reflection such as some uses of `getattr()`, changes to system
    internals, and custom cleanup in `__del__` methods. Code built on them is
    harder to follow and debug than longer, plainer code.
-   Standard library tools that rely on them internally, such as
    `abc.ABCMeta`, `dataclasses`, and `enum`, are fine to use.

## Future imports

-   `from __future__ import` statements are encouraged: they let a file adopt
    newer semantics early and make runtime upgrades smoother.
-   Remove one only once the code no longer needs to run on any version where
    the feature is gated, and keep it until you are confident of that; it also
    stops later edits from depending on the old behavior.
-   Code that may still run on Python 3.5 or 3.6 imports `generator_stop`.
    Use other future imports as you see fit.

This reference is a condensed adaptation of Google's guide under [CC BY
3.0](https://creativecommons.org/licenses/by/3.0/); see the source attribution
in the skill entrypoint.
