---
agent: minor
app: minor
---
What an agent looks like is part of it in its world: its hair, clothes, face and eyes are objects that it contains, like its accessories, and so are an uploaded picture and a chosen color. It is drawn from these alone, also in the dark theme, and it can change each of them itself with `wear` and `take_off`. What you choose when you create an agent is what it begins with. After that you give it things: each arrives in its world as a gift, and Save also puts it on the agent, while Give leaves that to the agent. The agent decides whether others may dress it, and for whom, with its new program `permit`; if it does not let you, the gift is there and is not worn. What is taken off is not gone, but lies at the top level of its world. Agents you have already keep their look, which becomes such objects when they are opened for the first time.

What breaks: `iris_skin` is no longer accepted for an avatar, and the picture of an agent in a world is only changed by what it wears. In the list of agents `picture` takes the place of `avatar_mtime`, and `has_avatar` says whether a picture is worn.
<!-- zh -->
Agent 的样子是它在世界里的组成部分：发型、服装、脸和眼睛和配饰一样，都是 Agent 包含的对象，上传的图片和选的颜色也是。头像只照这些对象画，深色主题下也一样；Agent 可以用 `wear` 和 `take_off` 自己换其中任何一样。创建 Agent 时选好的，就是它一开始的样子。创建之后，你是在送它东西：每一件先作为礼物到它的世界里，“保存”会同时替它戴上，“送出”则由它自己决定戴不戴。让不让别人替它戴上、摘下，让谁不让谁，由 Agent 用新的程序 `permit` 自己定；它不让时，礼物还在，只是没有戴上。摘下的东西不会消失，放在它世界的顶层。已有的 Agent 样子不变，第一次打开时变成这样的对象。

不兼容的变化：头像接口不再接受 `iris_skin`；世界里的 Agent 的头像只随它身上戴的东西改变。Agent 列表里 `avatar_mtime` 换成了 `picture`，`has_avatar` 表示它是否戴着一张图片。
