---
agent: patch
---
`the-harness agent restore FILE --replace` works again when it is run twice within one second. The second run used to fail with "Directory not empty", because both kept the replaced identity under the same name; now each replaced identity is kept in a folder of its own.
<!-- zh -->
在同一秒内连续两次运行 `the-harness agent restore FILE --replace` 现在都能成功。以前第二次会报 "Directory not empty"，因为两次都把被替换的身份存到同一个名字下；现在每个被替换的身份各有自己的文件夹。
