# Nexora — Engineering Productivity & Change Intelligence

## Overview

Nexora Team 3 is responsible for building the Engineering Productivity & Change Intelligence layer of the Nexora platform. It connects engineering activities with project and task context to provide visibility into software delivery performance, code changes, dependencies, and potential risks.

The goal is to help teams understand how software is being developed, how efficiently changes move through the delivery process, and what other components or ongoing work might be affected by a code change.

## Key Capabilities

- **Engineering Productivity:** Measure DORA metrics, pull request performance, review time, lead time, deployment trends, and engineering delivery insights.
- **Engineering Data Integration:** Connect repositories, branches, commits, pull requests, builds, and deployments through standardized engineering data models.
- **Work-to-Code Relationships:** Link tasks and projects with branches, commits, and pull requests to establish traceability between planned work and actual code changes.
- **Change Intelligence:** Analyze task intent and changed files to understand the scope of code changes.
- **Impact & Dependency Analysis:** Identify potentially affected components, dependencies, tests, and overlapping active work.
- **Scope Expansion Detection:** Highlight changes that may extend beyond the intended scope of a task and require further review.

## Technology Stack

- Python
- FastAPI
- PostgreSQL

## Architecture

Team 3 consumes normalized engineering data from the platform's integration layer and combines it with project, task, and organizational context. This data powers engineering metrics, insights, change analysis, and impact assessment through modular backend services and APIs.

## Objective

To provide actionable engineering insights, improve visibility into software delivery, connect work to code, and help teams identify potential risks before changes reach production.

