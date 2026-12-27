kind: fix

- **A repeating reminder moved "just this time" can be moved again.** There were then two with one name, and the model guessed, on the wrong day. "The bins reminder" is now the one coming up, and "cancel the bins reminder" asks which by their days.
- **"Add 5 minutes" to a timer says the time left.** The check on numbers took "45 minutes left" for a mistake and had the model rewrite it. Quick commands say what was worked out, so they aren't checked.
- **"Is the house locked up?" doesn't say yes when there's nothing to ask.** With no locks, or no door and window sensors, in Home Assistant, it says so. "Good night" and "I'm heading out" don't say locked or closed up then either.
