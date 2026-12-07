---
agent: patch
---

Strip `<style>`, `<script>`, `<noscript>`, `<svg>`, `<template>`, and HTML comments with entity decoding in `FeedWatch`, ignore webpage chrome (`<head>`, `<header>`, `<nav>`, `<footer>`, `<aside>`) in favor of `<main>`/`<article>` for stable HTML delta hashing, and auto-discover `<link rel="alternate">` RSS/Atom/JSON feeds during `FeedWatch.subscribe()`.
