# OpenFGA authorization model

`model.json` is the relationship model, in OpenFGA's JSON form (what the API accepts).
In the DSL it reads:

```
model
  schema 1.1
type user
type agent
type tenant
type host
  relations
    define member: [tenant, process]
    define process: [process]
    define user: member from process
type process
  relations
    define member: [user, agent]
type business_line
  relations
    define member: [user, agent]
type mandate
  relations
    define tenant: [tenant]
    define business_line: [business_line]
    define manager: [user]
    define viewer: manager or member from business_line
type domain
  relations
    define steward: [user]
    define participant: [process]
    define worker: member from participant
type persona
  relations
    define member: [user]
```

`host#user` is anyone (user or agent) working in one of the host's processes: who may
call a platform tool that requires no particular domain. `domain#participant` says which business processes work in a semantic domain (the
domain term of the entitlement intersection), and `domain#worker` is anyone (user or
agent) who is a member of such a process; `persona#member` gives each person their
persona (analyst, portfolio_manager, operations, compliance), which OPA's rules use.

`domain#steward` decides who may certify or deprecate crossings: the semantic domain's
stewards for its concepts, metrics and bindings, and `domain:estate` for every other
crossing (catalog, policy, principal and distribution).

Tuples are generated from `scenario.yaml` by `uv run python -m seed --only openfga`:
domain stewards, mandate managers, whole-business-line members (analysts, operations, compliance on both
sides, and agent ceilings), process members, and the host's tenants and processes.
