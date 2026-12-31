"""Image results shared by the assistant and the MCP adapter.

Only fields produced by known document tools may become a model image.
An arbitrary 'image' property (e.g. a stamp ID) must remain regular data.
"""
def extract(op,value):
    if not isinstance(value,dict):return []
    fields={
        "source_read":("image",),"pdf_thumbnail":("image",),"print_preview":("image",),
        "redaction_preview":("image",),"revision_compare":("image","before_image","after_image")
    }
    parts=[]
    for key in fields.get(op,()):
        data=value.get(key)
        if not isinstance(data,str) or not data:continue
        if op=="print_preview" and not data.startswith('data:'):
            data="data:image/png;base64,"+data
        if not data.startswith(("data:image/png;base64,","data:image/jpeg;base64,")):continue
        del value[key]
        parts.append((key,data))
    if op=="revision_compare" and parts:
        value["image_order"]=[{"image":"overlay","before_image":"earlier","after_image":"current"}[k] for k,_ in parts]
    return parts
