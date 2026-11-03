# Changelog

## 0.1.1

- An agent's message names its model even when the trace's model requests do not (the conversation's first model, then each model it changed to); it was shown as yours.
- A mail reads like one in a mail client: one column in the middle of the page; a folded message opens with a click anywhere on it, an open one folds by its header line only, so its text can be selected and copied; clicks on a header line or a folded row open and fold however fast they follow each other (a double click selects no word there); who wrote a message has the same size open and folded; the page is not drawn again under a selection; a mail opens at its newest agent message; folded and open messages line up.
- A conversation that takes no message any more can still be replied to: the reply goes on in a new conversation of the same topic, by the same model. `r` replies, `f` forwards, `s` stars.
- A mail's decision shows while it waits for you; a mail list's first words are shown without Markdown marks.

## 0.1.0

- The inbox: every conversation that waits for you is a mail, its model the sender (with its vendor's logo), its turn's decision under the message. Tab takes the recommended option and opens the next; 2 and 3 take the others; Enter confirms what cannot be undone and approvals, which Tab passes by.
- Topics: start one with a model and thinking effort; reply in as many rounds as you like; change a conversation's model or effort from the sender's menu; forward a mail to another model, which starts a conversation in the same topic; star a topic.
- An answer waits five seconds (Settings, `taptab.undo_seconds`) before it is sent, and can be taken back meanwhile.
- The `decide` skill and the taptab profile: only conversations taptab starts write each turn as a mail with one decision.
- `harness taptab` opens the page of the session host; its window comes to the front when a conversation needs you and the app's is not open.
