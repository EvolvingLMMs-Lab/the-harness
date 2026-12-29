---
computer: patch
---
`computer.browser_area` refuses a number with more than one minus sign (`0,--5,1280,720`), which was saved and then could not be read when the browser windows were laid out.
