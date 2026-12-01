# Engineering tools

This directory is a scaffold for optional, deterministic engineering
calculators used by the general-purpose harness. Each discipline README
identifies which capabilities are implemented and which remain planned.
The discipline folders group related tools by engineering capability. Shared
validation and federal economic factors live in `common/`; the discipline
READMEs remain the entry points for tool schemas and limitations.

Before adding a calculator, define and document:

- The narrow calculation or verification it supports.
- Required inputs, units, and the task evidence each input must come from.
- Assumptions, governing references when applicable, and unsupported cases.
- Expected structured output and how the harness should present limitations.
- Focused tests against independently checked examples and invalid inputs.

Do not silently infer missing project inputs or report an unimplemented check as
passing. Do not put task-specific answers or copied PLE task data here.
