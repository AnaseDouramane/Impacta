# shop (sample project)

A tiny project with a known dependency graph, used to test Impacta's
dependency analysis and test selection. `expected_graph.json` lists the
internal imports of each module and the modules each test file reaches.

It covers the cases the selector must handle:

- a leaf module (`shop.money`)
- relative imports (`shop.discounts`)
- a re-export through a package `__init__` (`shop.utils.slugify`)
- a subpackage (`shop.utils.strings`)
- an import guarded by `TYPE_CHECKING` (`shop.checkout`)
- a non-Python dependency read at runtime (`shop/data/tax_rates.json`)
