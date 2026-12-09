# IBM Bob Usage Guide - Ramp Equipment Parking Matrix

This document details how **IBM Bob** was utilized to create the **Ramp Equipment Parking Matrix** application.

## 1. Role & Persona Definition
IBM Bob operated as a **Senior Python Desktop Developer** specializing in grid coordinate validation, restriction rule checking, and canvas layout tools in Tkinter.

## 2. Prompt Engineering Strategy
* **Restriction Rule Engine:** Instructed Bob to evaluate equipment placement coordinates against restricted no-parking cells, highlighting rule violations instantly.
* **Python Suite Standard:** Adapted the Java Swing specification into a self-contained Python Tkinter utility.

## 3. Iterative Refinement & Collaboration Workflow
1. **Matrix Canvas Viewport:** Created an apron staging grid with marked stalls and hashed no-parking zones.
2. **Equipment Dragging:** Enabled dragging service tiles onto grid cells.
3. **Validation Rule Checker:** Added audit checks confirming compliance with ramp safety clearance rules.

## 4. Verification & Testing
Tested grid cell occupancy rules and verified no-parking zone violation alerts.