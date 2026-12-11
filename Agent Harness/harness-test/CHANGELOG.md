# Changelog

## Fixed

- add(): accumulated quantity instead of overwriting the existing value.
- add()/remove(): now raise ValueError when qty is not a positive integer (bools rejected).
- remove(): now raises KeyError explicitly for unknown names.
- remove(): now raises ValueError instead of allowing a negative quantity, leaving stock unchanged.
- remove(): now deletes the name when its quantity reaches exactly 0.
- total(): now returns the sum of quantities instead of the number of items.
- low_stock(): now includes quantities equal to the threshold (<= instead of <).
- low_stock(): now returns names sorted alphabetically.
