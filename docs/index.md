# Unitree G1

This manual describes the Living Proof Labs Unitree G1 robot package: the
pinned model, the published controllers and the `g1` robot provider. Start with the
[guide](guide.md) for installation, configuration and commands.

Living Proof Labs does not train the controllers. The package does not import
a simulator, and it does not grade. Physics and world translation stay with
the simulator that loads the robot by name. Its robot manifest declares which
scenarios this package records support for.

- [Documentation home](https://docs.livingprooflabs.com/)
- [Guide and quickstart](guide.md#tasks)
- [Generated contributor tasks](tasks.md)
- [Verification and publishing](verification.md)
- [Collision and wall-measurement coverage](collision-coverage.md)
- [Contribute, help and licensing](contribute.md)
- [Version and source](version.md)

Use Documentation home to discover the simulator, capability specifications,
verifier and reporter manuals. The recorded MuJoCo run uses the simulator
already in the shared livingproof image. This package does not depend on it.
The earlier verification results are kept in the
archived [livingproof-verification reports](https://docs.livingprooflabs.com/livingproof-verification/reports/index.html).
