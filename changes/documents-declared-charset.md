---
documents: patch
---
A text file that is not UTF-8 is read in the encoding its type says (`text/plain; charset=iso-8859-1`), where the encoding was guessed and could be guessed wrong. A file whose type says UTF-16 or UTF-32 is read in that encoding even where its bytes are also UTF-8, so ASCII text no longer comes out with a NUL after each letter.
