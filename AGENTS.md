# KSP mod source conventions

- Use English identifiers, enum members, comments, diagnostics, and test messages in mod source code.
- Keep Russian interface text in localization resources and reference localization keys from code.
- Persist stable language-independent identifiers and enum values; never use translated labels as save keys.

# Script validation

- After creating or modifying a script, always check user-defined variables, parameters, locks, and functions for case-insensitive collisions with system variables, built-in functions, and reserved names of the target scripting runtime. Rename conflicting identifiers before delivery.
- For kOS scripts, validate against the installed runtime and add-ons. Compile with the built-in function and binding registries supplied and `AllowClobberBuiltins = false`; compilation without these registries does not establish that identifiers are safe. Do not enable `CLOBBERBUILTINS` to bypass a collision. Distinguish intentional writes to supported system controls from user-defined identifiers.
