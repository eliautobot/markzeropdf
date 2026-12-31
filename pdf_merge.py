"""Copy PDF annotations as an object graph, including layers and replies.

PyMuPDF owns page contents, links and form fields. Its generic page insert
deliberately skips replies and doesn't merge the optional content catalog.
Reuse the page copy's MuPDF graft map so one source object always points to
one destination object, including when a layer is shared with page content.
Only the independent, in-memory donor is mutated.
"""
import store


def _layers(target, donor, m, dest, src, graft):
    def catalog(doc, pdf):
        return m.pdf_new_indirect(doc, pdf.pdf_catalog(), 0)
    def values(array):
        for i in range(m.pdf_array_len(array)):
            yield m.pdf_array_get(array, i)
    def extend(obj, key, entries):
        array = m.pdf_dict_gets(obj, key)
        if not m.pdf_is_array(array):
            array = m.pdf_new_array(dest, 4)
            m.pdf_dict_puts(obj, key, array)
        for v in entries:
            m.pdf_array_push(array, v)

    props = m.pdf_dict_gets(catalog(src, donor), "OCProperties")
    if not m.pdf_is_dict(props):
        return
    root = catalog(dest, target)
    previous = m.pdf_dict_gets(root, "OCProperties")
    incoming = graft(props)
    if not m.pdf_is_dict(previous):
        m.pdf_dict_puts(root, "OCProperties", incoming)
        return

    # Keep the existing default view. Explicit ON/OFF lists make imported
    # groups independent of the destination's BaseState. Labels need not be
    # unique; the identity is the layer object, never its display name.
    settings = m.pdf_dict_gets(previous, "D")
    if not m.pdf_is_dict(settings):
        settings = m.pdf_new_dict(dest, 6)
        m.pdf_dict_puts(previous, "D", settings)
    default = m.pdf_dict_gets(incoming, "D")
    layers = donor.get_ocgs()
    grouped = {"ON": [], "OFF": []}
    for item in values(m.pdf_dict_gets(props, "OCGs")):
        rec = layers.get(m.pdf_to_num(item))
        if rec is None:
            raise store.Problem("This PDF has an unreadable layer. Its pages were not merged.", 422)
        grouped["ON" if rec.get("on") else "OFF"].append(graft(item))
    extend(previous, "OCGs", values(m.pdf_dict_gets(incoming, "OCGs")))
    for key, items in grouped.items():
        if items:
            extend(settings, key, items)
    for key in ("Locked", "Order", "AS", "RBGroups"):
        items = m.pdf_dict_gets(default, key)
        if m.pdf_is_array(items):
            extend(settings, key, values(items))


def insert(target, donor, at, fitz):
    """Insert selected pages at zero-based at, keeping /P local to each page."""
    m = fitz.mupdf
    dest = fitz._as_pdf_document(target)
    src = fitz._as_pdf_document(donor)
    pending = {}
    for number in range(len(donor)):
        page = m.pdf_new_indirect(src, donor.page_xref(number), 0)
        annots = m.pdf_dict_gets(page, "Annots")
        for i in range(m.pdf_array_len(annots)):
            original = m.pdf_array_get(annots, i)
            if not m.pdf_is_dict(original):
                continue
            subtype = m.pdf_to_name(m.pdf_dict_gets(original, "Subtype"))
            if subtype in ("Link", "Widget"):
                continue
            # A page reference would otherwise graft the donor's entire
            # page tree, even the sheets that weren't selected.
            m.pdf_dict_dels(original, "P")
            pending.setdefault(number, []).append(original)
    target.insert_pdf(donor, start_at=at, annots=False, final=False)
    try:
        copy_map = target.Graftmaps[donor._graft_id].this
        def graft(obj):
            return m.pdf_graft_mapped_object(copy_map, obj)
        _layers(target, donor, m, dest, src, graft)
        for offset, originals in pending.items():
            page = m.pdf_new_indirect(dest, target.page_xref(at + offset), 0)
            items = m.pdf_dict_gets(page, "Annots")
            if not m.pdf_is_array(items):
                items = m.pdf_new_array(dest, len(originals))
                m.pdf_dict_puts(page, "Annots", items)
            for original in originals:
                copied = graft(original)
                if not m.pdf_is_indirect(copied):
                    copied = m.pdf_add_object(dest, copied)
                m.pdf_dict_puts(copied, "P", page)
                m.pdf_array_push(items, copied)
    finally:
        target.Graftmaps.pop(donor._graft_id, None)
