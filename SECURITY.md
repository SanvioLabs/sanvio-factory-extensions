# Security

Report a security problem privately through GitHub: on this repo's
**Security** tab, choose **Report a vulnerability**. Please don't open a
public issue for it.

Say what you found, how to reproduce it, and which commit you ran. Support is
best effort, with no service level, and fixes land on `main` only.

An extension runs inside a factory's loop, which runs an agent and then your
tests as the user that started it. The skeleton's README (*Where to run it*)
says how to keep that contained.
