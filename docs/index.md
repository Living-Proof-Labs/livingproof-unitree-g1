# Unitree G1

This manual describes the Living Proof Labs Unitree G1 robot package: the
pinned model, the published controllers and the MuJoCo adapter. Start with the
[guide](guide.md) for installation, configuration and commands.

The package runs in MuJoCo. Living Proof Labs does not train the controllers.
The adapter does not select a world or a scenario, and it does not grade.
Its robot manifest declares which scenarios the adapter supports.

- [Documentation home](https://docs.livingprooflabs.com/)
- [Guide and quickstart](guide.md#tasks)
- [Generated contributor tasks](tasks.md)
- [Verification and publishing](verification.md)
- [Verification reports](https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/)
- [Collision and wall-measurement coverage](collision-coverage.md)
- [Contribute, help and licensing](contribute.md)
- [Version and source](version.md)

Use Documentation home to discover the simulator, capability specifications,
verifier and reporter manuals. This package pins the simulator release its
adapter tests import. The scenario and world pins for CI live in the definitions
under `verifications/`, which the adapter never reads. Each release publishes
[Unitree G1's verification reports](https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/). The earlier results are kept in the
archived [livingproof-verification reports](https://docs.livingprooflabs.com/livingproof-verification/reports/index.html).
