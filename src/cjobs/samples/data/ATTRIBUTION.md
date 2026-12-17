# Sample geometries: GMTKN55 subsets (CC-BY-4.0)

The XYZ files in this directory are derived from the **GMTKN55** database.

- Original dataset: GMTKN55, L. Goerigk, A. Hansen, C. Bauer, S. Ehrlich, A. Najibi,
  S. Grimme, *Phys. Chem. Chem. Phys.* **2017**, *19*, 32184–32215.
  DOI: [10.1039/C7CP04913G](https://doi.org/10.1039/C7CP04913G)
- License: **Creative Commons Attribution 4.0 International (CC-BY-4.0)**,
  <https://creativecommons.org/licenses/by/4.0/legalcode>
- Upstream source of the coordinates: `whichconf/datasets/GMTKN55` checkout
  (`BHPERI/13ts_1a/struc.xyz`, `MCONF/1/struc.xyz`, `WATER27/H2O/struc.xyz`).

## Files

| File | Subset | Reference energy | Original authors |
|---|---|---|---|
| `bhperi_13ts_1a.xyz` | BHPERI `13ts_1a` (N2O + C2H4 cycloaddition TS, 9 atoms) | 27.6 kcal/mol, W1-F12/W2-F12 | A. Karton, L. Goerigk, *J. Comput. Chem.* **2015**, *36*, 622–632; V. Guner et al., *J. Phys. Chem. A* **2003**, *107*, 11445–11459; D. H. Ess, K. N. Houk, *J. Phys. Chem. A* **2005**, *109*, 9542–9553; T. C. Dinadayalane et al., *J. Phys. Chem. A* **2002**, *106*, 1627–1633 |
| `mconf_1_melatonin.xyz` | MCONF `1` (melatonin, global minimum, 33 atoms) | 0.0000 kcal/mol, DLPNO-CCSD(T)/CBS(aQZ/a5Z) | U. R. Fogueri, S. Kozuch, A. Karton, J. M. L. Martin, *J. Phys. Chem. A* **2013**, *117*, 2269–2277. DOI: [10.1021/jp312644t](https://doi.org/10.1021/jp312644t) |
| `water27_h2o.xyz` | WATER27 `H2O` monomer (B3LYP geometry, 3 atoms) | — | V. S. Bryantsev, M. S. Diallo, A. C. T. van Duin, W. A. Goddard III, *J. Chem. Theory Comput.* **2009**, *5*, 1016–1026. DOI: [10.1021/ct800549f](https://doi.org/10.1021/ct800549f) |

## Modifications

Only extraction and formatting were performed; **no coordinate was altered**:

1. Individual structures were extracted from the GMTKN55 tree.
2. Each was written as a plain XYZ file (atom count, comment line, Cartesian coordinates).
3. The energy annotation in the comment line was added.

Derived material remains licensed under CC-BY-4.0.
