# Python type annotations

Condensed from the type-annotated code policy (section 2.21) and the type
annotation style rules (section 3.19) of the [Google Python Style
Guide](https://google.github.io/styleguide/pyguide.html), checked on
2026-11-03. It supplements the [skill entrypoint](../SKILL.md).

Contents:

-   [Policy](#policy)
-   [General rules](#general-rules)
-   [Wrapping signatures](#wrapping-signatures)
-   [Forward references and defaults](#forward-references-and-defaults)
-   [None and unions](#none-and-unions)
-   [Type aliases](#type-aliases)
-   [Suppressions and variables](#suppressions-and-variables)
-   [Containers and generics](#containers-and-generics)
-   [Type variables and string types](#type-variables-and-string-types)
-   [Typing imports](#typing-imports)
-   [Circular dependencies](#circular-dependencies)

## Policy

-   Turning on type analysis is strongly encouraged whenever code is updated.
    New or changed public APIs get annotations, with type checking enabled in
    the build. The guide names [pyrefly](https://pyrefly.org/) as an example
    checker; use the checker the project has configured.
-   Keep annotations in the source files where feasible. Use `.pyi` stub files
    for third-party or extension modules.
-   When problems such as wrongly inferred types block adoption, leave a TODO
    or a bug link describing the blocker, in the build configuration or in the
    code as appropriate.

## General rules

-   Annotating `self` or `cls` is generally unnecessary; use `typing.Self`
    when correct types need it. `__init__` need not be annotated as returning
    `None`.
-   Use `Any` for a variable or return type that should not be expressed.
-   Not every function must be annotated. Annotate at least the public APIs,
    plus code prone to type errors or hard to understand, and balance safety
    and clarity against flexibility.
-   Add annotations as code becomes stable from a types perspective; mature
    code can often be annotated throughout without losing much flexibility.

## Wrapping signatures

-   Follow the normal indentation rules. Annotated signatures often end up
    with one parameter per line; a trailing comma after the last parameter
    puts the return type on its own line, as `) -> ReturnType:` aligned with
    `def`. Keeping the return type on the last parameter's line is also
    acceptable.
-   Break between parameters, not between a parameter name and its
    annotation, and keep the signature on one line when it fits.
-   Do not put the closing parenthesis on a new line aligned under the opening
    one; pylint allows it, but it reads worse.
-   Prefer not to break types. When one is too long, keep its sub-types
    unbroken. For a single name and type that cannot fit, consider an alias;
    as a last resort, break after the colon and indent the type by 4 spaces.

## Forward references and defaults

-   To use a class that is not yet defined in the same module, including
    inside its own definition, either add `from __future__ import annotations`
    or write the class name as a string.
-   Put spaces around `=` only for parameters that have both an annotation and
    a default, as in `count: int = 0`.

## None and unions

-   A parameter that can be `None` must declare it. In new code for Python
    3.10 and later, `X | None` is recommended; `Optional` and `Union` remain
    acceptable.
-   Do not rely on implicit optional types (`name: str = None`); write
    `name: str | None = None`. The guide's examples put `None` last and mark
    `Union[None, str]` as wrong.

## Type aliases

-   Give type aliases CapWords names, with a leading `_` when only the module
    uses them, and annotate them with `typing.TypeAlias` to distinguish them
    from ordinary globals.
-   Do not use an alias to rebind a symbol from another module in place of
    importing the module, which the import rules forbid. A private alias that
    shortens an inconveniently long type name is acceptable as long as it does
    not appear in public signatures.

## Suppressions and variables

-   `# type: ignore` disables type checking for one line. pyrefly also accepts
    error-specific suppressions written as `# pyrefly: ignore[error-name]`.
-   Annotate an internal variable whose type is hard or impossible to infer
    with an annotated assignment, `name: Type = value`.
-   Do not add new end-of-line `# type: Type` comments; they were needed only
    before Python 3.6.

## Containers and generics

-   A typed list holds a single type. A typed tuple holds either one repeated
    type, as in `tuple[int, ...]`, or a fixed number of possibly different
    types, as in `tuple[int, str]`, which is common for return values.
-   In signatures, prefer abstract container types such as
    `collections.abc.Sequence` to concrete ones such as `list`. When a
    concrete type is needed, use built-ins such as `tuple` rather than aliases
    such as `typing.Tuple`.
-   Specify type parameters for generic types; otherwise they default to
    `Any`, so a bare `Sequence` means `Sequence[Any]`. When `Any` really is
    the best parameter, write it explicitly, but check whether a `TypeVar`
    fits better.

## Type variables and string types

-   Generics commonly use type variables such as `TypeVar` and `ParamSpec`. A
    `TypeVar` may be constrained to listed types. Use the predefined `AnyStr`
    when several annotations must all be the same one of `str` or `bytes`.
-   A type variable needs a descriptive name unless it is both private and
    unconstrained. `_T` and `_P` are fine; a public `T`, a constrained `_T`,
    or a `_F` with a bound are not.
-   Use `str` for text and `bytes` for binary data. `typing.Text` exists only
    for Python 2 and 3 compatibility, so new code does not use it.

## Typing imports

-   Import symbols from `typing` and `collections.abc` directly; several may
    share one import line. Treat those names like keywords and do not define
    them in your own code. If one collides with an existing name in the
    module, import it under an alias with `as`.
-   Reserve conditional `if TYPE_CHECKING:` imports for exceptional cases in
    which the extra imports that type checking needs cannot be allowed at
    runtime; prefer refactoring so that ordinary top-level imports work.
-   Put that block right after the normal imports, with no blank lines inside
    it, sorted like a regular import list. Define only typing-only entities
    there, including aliases, and refer to its types as strings.

## Circular dependencies

-   An import cycle caused by typing is a code smell and a good candidate for
    refactoring; many build systems reject such cycles.
-   If the cycle must stay, replace the offending module with `Any` under a
    meaningful alias, and annotate with string types through that alias (any
    attribute of `Any` is `Any`). Separate the alias definition from the last
    import by one blank line.

This reference is a condensed adaptation of Google's guide under [CC BY
3.0](https://creativecommons.org/licenses/by/3.0/); see the source attribution
in the skill entrypoint.
