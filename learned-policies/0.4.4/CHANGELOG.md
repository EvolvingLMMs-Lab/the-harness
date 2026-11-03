# Changelog

## 0.4.4

- For the harness 0.66.1: the wam skill sends its prediction request with the core's `post_json`.

## 0.4.3

- For the harness 0.65: the wam skill and the OpenWAM server decode and encode with the core's `decode_data_url` and `image_data_url`.

## 0.4.2

- For the harness 0.65: the wam skill encodes its frames with the core's `image_data_url`.

## 0.4.1

- For the harness 0.64: Depends on perception 0.5 (its frame difference and ONNX model).

## 0.4.0

- For the harness 0.63: The world-model skill's images go through perception's data URLs; it depends on perception.

## 0.3.1

- For the harness 0.62.2: The policy server lock is the core's file_lock, on every platform.

## 0.3.0

- For the harness 0.59: The policy server's lock is the package's (harness_learned_policies/policy_server.py).

## 0.2.0

- For the harness 0.58: Imports what moved out of harness.sdk from the packages that hold it now.

## 0.1.0

- First release as a package of its own (moved out of the harness core).
