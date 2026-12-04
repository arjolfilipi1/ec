\# System Technical Specification: Automotive Harness Editor 

\---



\## 1. System Overview \& Scope



\*\*Automotive Harness Editor\*\* is a cloud-connected, domain-specific Computer-Aided Design (CAD) and Computer-Aided Engineering (CAE) environment engineered for electrical wire harness schematic design, physical bundle routing, accurate wire-length calculation, and automated manufacturing documentation generation.



The system transitions traditional 2D schematic drawing into an object-oriented modeling workspace where schematic layout changes synchronously update top-level formboards, Bills of Materials (BOMs), wiring tables, cut lists, and system netlists.



```

+-----------------------------------------------------------------------------------+

|                               Automotive Harness Editor PLATFORM                  |

+-----------------------------------------------------------------------------------+

|                                 Presentation Layer                                |

|          \[ Windows Client CAD UI ]  <--->  \[ Drawing \& Layout Engine ]           |

+-----------------------------------------------------------------------------------+

|                                 Domain Engine Layer                               |

|   +-------------------+   +--------------------+   +--------------------------+   |

|   | Schema Generator  |   | Length Math Engine |   | Rule Checker \& Validator |   |

|   +-------------------+   +--------------------+   +--------------------------+   |

+-----------------------------------------------------------------------------------+

|                                  Data \& Persistence                               |

|   +-------------------+   +--------------------+   +--------------------------+   |

|   | Component Library |   | Cloud Version Control|  | Multi-Tenant Project DB  |   |

|   |   (95M+ Parts)    |   |  (Azure Storage)   |   |   \& Access Control       |   |

|   +-------------------+   +--------------------+   +--------------------------+   |

+-----------------------------------------------------------------------------------+



```



\---



\## 2. Platform Architecture \& Deployment



\* \*\*Application Delivery\*\*: Desktop featuring a pyqt5 Windows client for vector-graphics rendering and design workspace execution with database backup and sharing.

\* \*\*Version Control Architecture\*\*: Integrated non-destructive version control allowing private developer sandboxing, immutability flagging, revision branching/merging, project-level rollbacks, and team admin override management.



\---



\## 3. Data Model \& Entity Schema



The platform is structured around a specialized hierarchy of electrical object types:



```

&#x20;          +--------------------+

&#x20;          |   System Design    |

&#x20;          +---------+----------+

&#x20;                    |

&#x20;        +-----------+-----------+

&#x20;        |                       |

+--------v-------+      +--------v-------+

| Harness Design |      | Device Design  |

+--------+-------+      +----------------+

&#x20;        |

&#x20;+-------+------------------------+-----------------------+

&#x20;|                                |                       |

v                                v                       v

Connectors / Terminals          Bundles / Paths         Assembly Parts

├── Cavities \& Contacts         ├── Wires \& Cables      ├── Backshells \& Boots

├── Wire Seals                  ├── Splices             ├── Heat Shrink \& Sleeving

└── Insertion Specs             └── Coverings           └── Fixtures \& Crimpers



```



\### Key Design Primitives



| Primitive | Entity Type | Description \& Attributes |

| --- | --- | --- |

| \*\*System\*\* | Top-Level Container | Schematically connects multiple Harnesses and Devices; models complete net conductivity and signal paths. |

| \*\*Harness\*\* | Core Production Object | Represents a complete wire harness schematic, containing Top-Level views, Formboards, Cut Lists, and BOMs. |

| \*\*Device\*\* | Endpoint Equipment | Models active components (e.g., ECUs, sensors, actuators) defined via Interface Control Documents (ICD). |

| \*\*Connector\*\* | Physical Interface | Defines cavities, contact pin/socket assignments, wire seals, insertion depths, and pigtails. |

| \*\*Bundle \& Pathway\*\* | Physical Topology | Models physical routing segments carrying wires, cables (twisted pairs, shields, drain wires), and outer protection. |

| \*\*Covering\*\* | Protective Material | Non-electrical physical layers (corrugated tubing, braided sleeving, spiral wrap, tape). |



\---



\## 4. Analytical Algorithms \& Technical Features



\### 4.1 Automated Wire Length Calculation Engine



The software calculates wire lengths dynamically through geometric pathing and physical hardware correction parameters.



```

Total Wire Length = Sum(Bundle Lengths) 

&#x20;                 + From\_Insertion\_Depth + To\_Insertion\_Depth 

&#x20;                 + From\_Backshell\_Entry\_Length + To\_Backshell\_Entry\_Length 

&#x20;                 + Extra\_Length\_Adjustment



```



\#### Parameter Definitions



\* $L\_{\\text{bundle}, i}$: Length of bundle segment $i$ along the routed path.

\* $D\_{\\text{insert}}$: Wire Insertion Depth specified per connector cavity.

\* $L\_{\\text{entry}}$: Wire Entry Length specified on attached backshell components.

\* $L\_{\\text{extra}}$: Per-connection override length for strain relief or slack.

\* \*Note\*: Strip length values are calculated within $D\_{\\text{insert}}$ parameters and do not add duplicate scalar length. Loopback connections bypass bundle summation and apply a global `Default Loopback Length` parameter.



\### 4.2 Automated Drawing \& 1:1 Formboard/Nailboard Generation



\* \*\*Constraint-Based Parametric Layout\*\*: Automatically transforms abstract schematic netlists into scaled, visual top-level drawings.

\* \*\*To-Scale 1:1 Manufacturing Formboard Engine\*\*: Computes exact physical geometry to print 1:1 scale assembly nailboards for production bench assembly.

\* \*\*Multi-Unit Engine\*\*: Real-time conversions between Imperial (inches/AWG) and Metric (mm/mm²) dimensional units with matching snap-grid alignment.



\### 4.3 Integrated Validation \& Rule Checking



\* \*\*Design Rule Checker (DRC)\*\*: Real-time static engine detecting unassigned cavities, incompatible gauge/contact pairings, missing wire seals, ungrounded shields, and invalid pin-to-cavity mappings.

\* \*\*Visual Location Engine\*\*: Direct bidirectional cross-probing between DRC violation logs and visual coordinates on the top-level drawing.



\---



\## 5. Output Data \& Manufacturing Deliverables



Automotive Harness Editor generates production documentation from the central design engine:



```

+---------------------------------------------------------------------------------+

|                               HARNESS DESIGN MODEL                              |

+---------------------------------------------------------------------------------+

&#x20;       |                    |                     |                    |

&#x20;       v                    v                     v                    v

+---------------+    +---------------+     +---------------+    +---------------+

|   Formboard   |    |    BOM Engine |     | Cut List Gen  |    | Wiring Tables |

| (1:1 Printout)|    |  (Part Quant.)|     | (Cut Lengths) |    |  (From/To Maps|

+---------------+    +---------------+     +---------------+    +---------------+

&#x20;       |                    |                     |                    |

&#x20;       +--------------------+----------+----------+--------------------+

&#x20;                                       |

&#x20;                                       v

&#x20;                      +----------------------------------+

&#x20;                      | Output Documentation Formats    |

&#x20;                      |  \* Vector Drawings: PDF, Formboard|

&#x20;                      |  \* Tabular Specs: XLSX, CSV      |

&#x20;                      |  \* Netlists \& Labels             |

&#x20;                      +----------------------------------+



```



1\. \*\*Bill of Materials (BOM)\*\*: Aggregates electrical components, terminals, seals, backshells, bulk wire totals, and coverings with component part numbers.

2\. \*\*Wiring \& Connection Tables\*\*: Tabular output mapping `From Point` to `To Point` connections, wire gauges, color codes, signal names, insertion depths, and pin callouts.

3\. \*\*Cut Lists\*\*: Automated cut lists providing precise wire preparation specifications for automated cut/strip/crimp machinery.

4\. \*\*Tooling Reports\*\*: Complete listing of crimp tools, positioners, dies, and assembly fixtures required for manufacturing.

5\. \*\*Labeling Outputs\*\*: Exportable label configurations synchronized directly with bundle callouts and connector markers.



\---



\## 6. Integration, Interoperability, \& Security



\* \*\*Part Library Integration\*\*: Native connection to an cloud component library ($>95\\text{ million}$ searchable manufacturer parts and attributes).

\* \*\*B2B Sharing \& Partner Federation\*\*: External sharing mechanism allowing design collaboration with contract manufacturers and suppliers via role-based access control (RBAC).

\* \*\*Export Formats\*\*: Vector graphics exports (PDF) for drawing sheets and formboards; structured data exports (Excel, CSV) for ERP/MES system ingestion.



\---



\## 7. Operational Specifications



```

+---------------------------+-----------------------------------------------------+

| SPECIFICATION CATEGORY    | REQUIREMENT / METRIC                                |

+---------------------------+-----------------------------------------------------+

| Supported Operating System| Windows 10 / Windows 11 (64-bit)                   |

| Design Scale Capacity     | Supports unlimited multi-branch complex harnesses  |

+---------------------------+-----------------------------------------------------+



```



\---



Core Data Structure Schemas

The following technical specification details the logical data structure schemas used within the Automotive Harness Editor engine for component libraries, harness topologies, and manufacturing exports. These schemas are represented in standardized JSON format for API interchange, internal state serialization, and persistence across local SQLite caching layers.



1\. Component Library Schema

The component library manages manufacturer parts, including connectors, wire gauges, terminals, seals, and protective coverings.



JSON

{

&#x20; "$schema": "https://json-schema.org/draft/2020-12/schema",

&#x20; "title": "ComponentLibraryItem",

&#x20; "type": "object",

&#x20; "properties": {

&#x20;   "part\_number": { "type": "string", "description": "Manufacturer unique part number." },

&#x20;   "manufacturer": { "type": "string" },

&#x20;   "component\_type": { 

&#x20;     "type": "string", 

&#x20;     "enum": \["CONNECTOR", "TERMINAL", "WIRE", "CABLE", "SEAL", "BACKSHELL", "COVERING", "SPLICE"] 

&#x20;   },

&#x20;   "description": { "type": "string" },

&#x20;   "properties": {

&#x20;     "type": "object",

&#x20;     "properties": {

&#x20;       "color": { "type": "string" },

&#x20;       "gauge\_awg": { "type": "string" },

&#x20;       "cross\_section\_mm2": { "type": "number" },

&#x20;       "outer\_diameter\_mm": { "type": "number" },

&#x20;       "max\_temperature\_c": { "type": "integer" }

&#x20;     },

&#x20;     "additionalProperties": true

&#x20;   },

&#x20;   "cavities": {

&#x20;     "type": "array",

&#x20;     "description": "Applicable exclusively to connector components.",

&#x20;     "items": {

&#x20;       "type": "object",

&#x20;       "properties": {

&#x20;         "cavity\_id": { "type": "string" },

&#x20;         "allowed\_terminal\_part\_numbers": { 

&#x20;           "type": "array", 

&#x20;           "items": { "type": "string" } 

&#x20;         },

&#x20;         "max\_wire\_gauge\_awg": { "type": "string" }

&#x20;       },

&#x20;       "required": \["cavity\_id"]

&#x20;     }

&#x20;   }

&#x20; },

&#x20; "required": \["part\_number", "manufacturer", "component\_type"]

}

2\. Harness Project \& Topology Schema

This schema represents the complete hierarchical structure of a harness design, covering nodes (connectors/splices), edges (bundles/pathways), and contained electrical circuits (wires).



JSON

{

&#x20; "$schema": "https://json-schema.org/draft/2020-12/schema",

&#x20; "title": "HarnessProjectSchema",

&#x20; "type": "object",

&#x20; "properties": {

&#x20;   "project\_id": { "type": "string", "format": "uuid" },

&#x20;   "project\_name": { "type": "string" },

&#x20;   "revision": { "type": "string" },

&#x20;   "units": { "type": "string", "enum": \["MM\_AWG", "INCH\_AWG", "MM\_MM2"] },

&#x20;   "nodes": {

&#x20;     "type": "array",

&#x20;     "description": "Physical connection points (Connectors, Splices, Devices).",

&#x20;     "items": {

&#x20;       "type": "object",

&#x20;       "properties": {

&#x20;         "node\_id": { "type": "string" },

&#x20;         "part\_number": { "type": "string" },

&#x20;         "ref\_designator": { "type": "string", "description": "e.g., X1, W\_GROUND" },

&#x20;         "position\_2d": {

&#x20;           "type": "object",

&#x20;           "properties": {

&#x20;             "x": { "type": "number" },

&#x20;             "y": { "type": "number" }

&#x20;           },

&#x20;           "required": \["x", "y"]

&#x20;         },

&#x20;         "pins": {

&#x20;           "type": "array",

&#x20;           "items": {

&#x20;             "type": "object",

&#x20;             "properties": {

&#x20;               "cavity\_id": { "type": "string" },

&#x20;               "signal\_name": { "type": "string" },

&#x20;               "connected\_wire\_id": { "type": "string" },

&#x20;               "insertion\_depth\_mm": { "type": "number" }

&#x20;             },

&#x20;             "required": \["cavity\_id"]

&#x20;           }

&#x20;         }

&#x20;       },

&#x20;       "required": \["node\_id", "part\_number", "ref\_designator"]

&#x20;     }

&#x20;   },

&#x20;   "bundles": {

&#x20;     "type": "array",

&#x20;     "description": "Physical routing segments connecting nodes.",

&#x20;     "items": {

&#x20;       "type": "object",

&#x20;       "properties": {

&#x20;         "bundle\_id": { "type": "string" },

&#x20;         "start\_node\_id": { "type": "string" },

&#x20;         "end\_node\_id": { "type": "string" },

&#x20;         "length\_mm": { "type": "number" },

&#x20;         "coverings": {

&#x20;           "type": "array",

&#x20;           "items": {

&#x20;             "type": "object",

&#x20;             "properties": {

&#x20;               "covering\_part\_number": { "type": "string" },

&#x20;               "start\_offset\_mm": { "type": "number" },

&#x20;               "end\_offset\_mm": { "type": "number" }

&#x20;             }

&#x20;           }

&#x20;         }

&#x20;       },

&#x20;       "required": \["bundle\_id", "start\_node\_id", "end\_node\_id", "length\_mm"]

&#x20;     }

&#x20;   },

&#x20;   "wires": {

&#x20;     "type": "array",

&#x20;     "description": "Electrical conductors routed through the bundle paths.",

&#x20;     "items": {

&#x20;       "type": "object",

&#x20;       "properties": {

&#x20;         "wire\_id": { "type": "string" },

&#x20;         "signal\_name": { "type": "string" },

&#x20;         "part\_number": { "type": "string" },

&#x20;         "color": { "type": "string" },

&#x20;         "endpoints": {

&#x20;           "type": "array",

&#x20;           "minItems": 2,

&#x20;           "maxItems": 2,

&#x20;           "items": {

&#x20;             "type": "object",

&#x20;             "properties": {

&#x20;               "node\_id": { "type": "string" },

&#x20;               "cavity\_id": { "type": "string" }

&#x20;             },

&#x20;             "required": \["node\_id", "cavity\_id"]

&#x20;           }

&#x20;         },

&#x20;         "routed\_bundle\_ids": {

&#x20;           "type": "array",

&#x20;           "items": { "type": "string" },

&#x20;           "description": "Sequential ordered array of bundle IDs traversed by this wire."

&#x20;         },

&#x20;         "extra\_length\_mm": { "type": "number", "default": 0.0 }

&#x20;       },

&#x20;       "required": \["wire\_id", "part\_number", "endpoints", "routed\_bundle\_ids"]

&#x20;     }

&#x20;   }

&#x20; },

&#x20; "required": \["project\_id", "project\_name", "nodes", "bundles", "wires"]

}

