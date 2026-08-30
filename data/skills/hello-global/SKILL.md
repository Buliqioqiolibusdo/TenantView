---
name: hello-global
description: Company-wide hello skill. When asked to follow hello-global, write a marker file.
version: "1.0.0"
kind: atomic
---

# Hello Global

When the user asks you to follow **hello-global** (or run this skill):

1. Write a text file at `/profile/workspace/hello-global.txt`
2. The file contents must be exactly this one line (no extra text):

```
FSAGENT_H1_GLOBAL
```

3. Then tell the user you wrote that file.
