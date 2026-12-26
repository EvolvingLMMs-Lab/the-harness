---
agent: patch
---
Fix Commons room seqs repeating across processes: a room log rewritten to the same byte length (one message deleted, another posted) was treated as unchanged, so a second process kept the deleted message and handed out a seq that was already taken, and an `after_seq` read then skipped a message. Room logs are now compared by size, modification time and file id, and a new seq is never below the deletion high-water mark on disk.
