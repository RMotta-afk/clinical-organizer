# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Next.js frontend in `frontend/` and the existing FastAPI and PostgreSQL service.

## Product Purpose

Give the operator a simple screen for uploading a digital certificate and submitting a Brazilian service invoice. The first frontend is for exercising the existing NFS-e workflow.

## Operating Context

The local backend can simulate NFS-e or connect to Produção Restrita. It authenticates fiscal requests and stores the certificate and password encrypted in PostgreSQL.

## Capabilities and Constraints

- Register an issuer if needed, upload a password-protected PFX, and enter the invoice details required by the API.
- Show the submission result from the backend.
- Use Brazilian Portuguese for the application interface.
