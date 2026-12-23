package zhiyu

import rego.v1

default allow := false

allow if {
    input.active == true
    input.purpose == input.grant.purpose
    input.tool in input.grant.actions
    input.resource.id in input.grant.resources
    input.purpose in input.resource.purposes
    by_resource := object.get(input.grant, "resource_fields", {input.resource.id: input.grant.fields})
    every field in input.fields {
        field in input.grant.fields
        field in by_resource[input.resource.id]
    }
    input.recipient in input.grant.recipients
}
