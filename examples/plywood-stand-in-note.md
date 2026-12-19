# Experimental plywood examples: the aluminium stand-in

The designer has no values for 3 mm plywood (#45). Its [experimental plywood material](../docs/guide.md#plywood-experimental) belongs to 4 mm three-ply birch sheet and does not apply here. The 3 mm birch plywood examples model every compliant part with `Al6061T6` as a stand-in, and each project name says so. They are experimental: none has been cut or measured.

## What the audit can establish

With an imposed input displacement and a single linear-elastic modulus, the travel, gain, deformed shape and strain do not depend on the modulus. Within that linear, isotropic model these results carry over to plywood. Strain is the designer's stress divided by 69,000 MPa, the stand-in modulus.

Every force scales with the modulus. A plywood force estimate is the designer's force × E_ply / 69 GPa. E_ply is an assumption that the user has to supply. The examples use 5–11 GPa.

## What it cannot establish

- **Strength.** The audit's yield, fatigue and stress margins use aluminium strength limits: 276 MPa yield and a 96 MPa fatigue placeholder from the designer's material table. An `audit-valid` badge or a stress margin says nothing about plywood strength. Compare the strain with limits for the sheet you use.
- **Grain direction.** The model is isotropic, but plywood is not. Scaling by one modulus does not check the grain direction. Each example states which way the face grain must run.
- **Moisture and creep.** Scaling the force does not account for moisture or for creep under a sustained deflection. Both change the stiffness and strength of wood.
- **Process.** These projects were checked with the wire-EDM defaults. Their results do not validate a diode-laser process. The drawings are nominal, with no kerf compensation.
