# Word lists of the generated passwords

One file per language, one word per line: lowercase ASCII (accents removed), 3 to 6 letters (up to 7 in Spanish, Italian
and Portuguese), without rude, violent or sexual words. Languages written in another script use the English list.

The lists are public knowledge: the strength comes from the number of possible passwords (`security.generate_password`),
never from hiding the words. Removing words weakens the passwords; `tests/test_passwords.py` checks the minimum.

Merged and filtered from:

| File | Sources |
|---|---|
| `en.txt` | [EFF large wordlist](https://www.eff.org/dice) (CC BY 3.0 US), [BIP-39](https://github.com/bitcoin/bips/tree/master/bip-0039) (MIT) |
| `fr.txt` | [Tango's list](https://github.com/ulif/diceware) (CC0), BIP-39 (MIT), [Monero](https://github.com/monero-project/monero/tree/master/src/mnemonics) (BSD-3-Clause, © The Monero Project) |
| `de.txt` | [Uli Fouquet's list](https://github.com/ulif/diceware) (CC BY 3.0), Monero (BSD-3-Clause) |
| `es.txt`, `it.txt`, `pt.txt` | BIP-39 (MIT), Monero (BSD-3-Clause) |
