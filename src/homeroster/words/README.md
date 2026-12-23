# Word lists of the generated passwords

One file per language, 12,000 words each, one per line: lowercase ASCII (accents removed), 3 to 8 letters. Rude, violent
or sexual words are removed as far as spotted: please report the others. Languages written in another script use the
English list, so that passwords can be typed on any keyboard.

The lists are public knowledge: the strength comes from the number of possible passwords (`security.generate_password`),
never from hiding the words. Replace a word you remove: `tests/test_passwords.py` checks that 12,000 remain.

## Licence

Unlike the code (MIT), the lists are under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). They are
merged and filtered from:

- [FrequencyWords](https://github.com/hermitdave/FrequencyWords) by Hermit Dave (CC BY-SA 4.0), made from OpenSubtitles:
  the most used words. Only those known to the [Hunspell dictionaries](https://github.com/wooorm/dictionaries) are kept.
- `en.txt`: [EFF large wordlist](https://www.eff.org/dice) (CC BY 3.0 US), [BIP-39](https://github.com/bitcoin/bips/tree/master/bip-0039) (MIT)
- `fr.txt`: [Tango's list](https://github.com/ulif/diceware) (CC0), BIP-39 (MIT), [Monero](https://github.com/monero-project/monero/tree/master/src/mnemonics) (BSD-3-Clause, © The Monero Project)
- `de.txt`: [Uli Fouquet's list](https://github.com/ulif/diceware) (CC BY 3.0), Monero (BSD-3-Clause)
- `es.txt`, `it.txt`, `pt.txt`: BIP-39 (MIT), Monero (BSD-3-Clause)
