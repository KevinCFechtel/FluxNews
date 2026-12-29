use html5ever::{parse_document, tendril::TendrilSink};

use crate::article_content;
use crate::domain::{
    DetailRenderingMode, ReaderBlock, ReaderDefinitionListDefinition, ReaderDefinitionListItem,
    ReaderDocument, ReaderInline, ReaderListItem,
};
use crate::html_dom::{Dom, Handle, NodeData};

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct ArticleDocument {
    blocks: Vec<ReaderBlock>,
    has_simplified_content: bool,
}

const IGNORED: &[&str] = &[
    "head", "noscript", "script", "style", "template", "svg", "canvas", "form", "input",
];
const WRAPPERS: &[&str] = &[
    "article",
    "body",
    "html",
    "div",
    "figure",
    "figcaption",
    "main",
    "section",
    "span",
    "header",
    "footer",
    "aside",
    "details",
    "summary",
];

pub(crate) fn parse(content: &str, article_url: &str) -> ArticleDocument {
    let content = article_content::processing_html(content);
    let html = content.as_ref();
    if !article_content::contains_html_markup(html) {
        return ArticleDocument {
            blocks: text_block(html),
            has_simplified_content: false,
        };
    }
    let base = url::Url::parse(article_url).ok();
    let dom = match std::panic::catch_unwind(|| {
        parse_document(Dom::default(), Default::default())
            .from_utf8()
            .one(html.as_bytes())
    }) {
        Ok(dom) => dom,
        Err(_) => {
            return ArticleDocument {
                blocks: text_block(html),
                has_simplified_content: true,
            };
        }
    };
    let mut simplified = false;
    let blocks = blocks_from_children(
        &dom.document.children.borrow(),
        base.as_ref(),
        &mut simplified,
    );
    ArticleDocument {
        blocks,
        has_simplified_content: simplified,
    }
}

#[cfg(test)]
pub(crate) fn project(
    document: ArticleDocument,
    mode: DetailRenderingMode,
    limit: Option<u32>,
) -> ReaderDocument {
    project_with_fallback_image(document, mode, limit, None)
}

pub(crate) fn project_with_fallback_image(
    document: ArticleDocument,
    mode: DetailRenderingMode,
    limit: Option<u32>,
    fallback_image_url: Option<&str>,
) -> ReaderDocument {
    let mut blocks = project_blocks(document.blocks, mode);
    if mode == DetailRenderingMode::Rendered
        && !contains_image(&blocks)
        && fallback_image_url.is_some_and(valid_image_url)
    {
        blocks.insert(
            0,
            ReaderBlock::Image {
                url: fallback_image_url.expect("checked above").to_string(),
                alt: None,
                link: None,
            },
        );
    }
    let (blocks, was_truncated) = if let Some(limit) = limit {
        truncate(blocks, limit)
    } else {
        (blocks, false)
    };
    ReaderDocument {
        blocks,
        has_simplified_content: document.has_simplified_content,
        was_truncated,
    }
}

fn contains_image(blocks: &[ReaderBlock]) -> bool {
    blocks.iter().any(|block| match block {
        ReaderBlock::Image { .. } => true,
        ReaderBlock::List { items, .. } => items.iter().any(|item| contains_image(&item.blocks)),
        ReaderBlock::Quote { blocks } => contains_image(blocks),
        ReaderBlock::DefinitionList { items } => items.iter().any(|item| {
            contains_image(&item.term)
                || item
                    .definitions
                    .iter()
                    .any(|definition| contains_image(&definition.blocks))
        }),
        _ => false,
    })
}

fn valid_image_url(value: &str) -> bool {
    url::Url::parse(value)
        .map(|url| matches!(url.scheme(), "http" | "https"))
        .unwrap_or(false)
}

fn blocks_from_children(
    children: &[Handle],
    base: Option<&url::Url>,
    simplified: &mut bool,
) -> Vec<ReaderBlock> {
    let mut blocks = Vec::new();
    let mut inline = Vec::new();
    for child in children {
        match element_tag(child).as_deref() {
            Some(tag) if IGNORED.contains(&tag) => {}
            Some("p") => {
                flush_inline(&mut blocks, &mut inline);
                blocks.extend(content_blocks(child, base, simplified));
            }
            Some(tag) if matches!(tag, "h1" | "h2" | "h3" | "h4" | "h5" | "h6") => {
                flush_inline(&mut blocks, &mut inline);
                let inlines = inlines(child, base);
                if !inline_text(&inlines).trim().is_empty() {
                    blocks.push(ReaderBlock::Heading {
                        level: tag[1..].parse().unwrap_or(1),
                        inlines,
                    });
                }
                let images = table_images(child, base);
                if !images.is_empty() {
                    // Heading blocks cannot contain image blocks in the shared
                    // semantic model. Preserve the images and expose the
                    // simplified heading structure instead of dropping either
                    // the images or the preceding content block.
                    *simplified = true;
                    blocks.extend(images);
                }
            }
            Some("img") => {
                flush_inline(&mut blocks, &mut inline);
                if let Some(url) = image_url(child, base) {
                    blocks.push(ReaderBlock::Image {
                        url,
                        alt: attr(child, "alt"),
                        link: None,
                    });
                }
            }
            // An anchor with block children and no direct image must use the
            // recursive block path. Direct image links still use the helper
            // that preserves linked images and captions.
            Some("a") if image_child(child).is_some() || !has_block_child(child) => {
                append_inline_with_images(&mut blocks, &mut inline, child, base, simplified)
            }
            Some("ul") | Some("ol") => {
                flush_inline(&mut blocks, &mut inline);
                blocks.push(list(child, base, simplified));
            }
            Some("dl") => {
                flush_inline(&mut blocks, &mut inline);
                blocks.push(definition_list(child, base, simplified));
            }
            Some("blockquote") => {
                flush_inline(&mut blocks, &mut inline);
                blocks.push(ReaderBlock::Quote {
                    blocks: blocks_from_children(&child.children.borrow(), base, simplified),
                });
            }
            Some("pre") => {
                flush_inline(&mut blocks, &mut inline);
                let text = text_content(child);
                if !text.trim().is_empty() {
                    blocks.push(ReaderBlock::CodeBlock { text });
                }
            }
            Some("hr") => {
                flush_inline(&mut blocks, &mut inline);
                blocks.push(ReaderBlock::HorizontalRule);
            }
            Some("iframe") | Some("embed") | Some("object") | Some("video") | Some("audio") => {
                flush_inline(&mut blocks, &mut inline);
                *simplified = true;
                if let Some(url) =
                    resolved_attr(child, "src", base).or_else(|| resolved_attr(child, "data", base))
                {
                    blocks.push(ReaderBlock::ExternalContent {
                        url,
                        label: Some("External content".into()),
                    });
                }
            }
            Some("table") => {
                flush_inline(&mut blocks, &mut inline);
                *simplified = true;
                blocks.extend(table_blocks(child, base, simplified));
            }
            Some(tag) if WRAPPERS.contains(&tag) => {
                flush_inline(&mut blocks, &mut inline);
                blocks.extend(blocks_from_children(
                    &child.children.borrow(),
                    base,
                    simplified,
                ));
            }
            _ if has_block_child(child) => {
                flush_inline(&mut blocks, &mut inline);
                blocks.extend(blocks_from_children(
                    &child.children.borrow(),
                    base,
                    simplified,
                ));
            }
            _ => append_inline_with_images(&mut blocks, &mut inline, child, base, simplified),
        }
    }
    flush_inline(&mut blocks, &mut inline);
    blocks
}

fn list(node: &Handle, base: Option<&url::Url>, simplified: &mut bool) -> ReaderBlock {
    let ordered = element_tag(node).as_deref() == Some("ol");
    let items = node
        .children
        .borrow()
        .iter()
        .filter(|child| element_tag(child).as_deref() == Some("li"))
        .map(|child| ReaderListItem {
            task_list_checked: task_list_checked(child),
            blocks: blocks_from_children(&child.children.borrow(), base, simplified),
        })
        .filter(|item| !item.blocks.is_empty() || item.task_list_checked.is_some())
        .collect();
    ReaderBlock::List { ordered, items }
}

fn task_list_checked(node: &Handle) -> Option<bool> {
    for child in node.children.borrow().iter() {
        match &child.data {
            NodeData::Text { contents } if contents.borrow().trim().is_empty() => continue,
            NodeData::Text { .. } => return None,
            NodeData::Element { name, .. } => match name.local.as_ref() {
                "input" => return task_checkbox_state(child),
                "p" => return task_list_checked(child),
                _ => return None,
            },
            _ => continue,
        }
    }
    None
}

fn task_checkbox_state(node: &Handle) -> Option<bool> {
    let is_checkbox =
        attr(node, "type").is_some_and(|value| value.eq_ignore_ascii_case("checkbox"));
    (is_checkbox && has_attr(node, "disabled")).then(|| has_attr(node, "checked"))
}

fn definition_list(node: &Handle, base: Option<&url::Url>, simplified: &mut bool) -> ReaderBlock {
    let mut items = Vec::new();
    collect_definition_list_items(node, base, simplified, &mut items);
    ReaderBlock::DefinitionList { items }
}

fn collect_definition_list_items(
    node: &Handle,
    base: Option<&url::Url>,
    simplified: &mut bool,
    items: &mut Vec<ReaderDefinitionListItem>,
) {
    if matches!(element_tag(node).as_deref(), Some(tag) if IGNORED.contains(&tag)) {
        return;
    }
    for child in node.children.borrow().iter() {
        match element_tag(child).as_deref() {
            Some("dt") => items.push(ReaderDefinitionListItem {
                term: blocks_from_children(&child.children.borrow(), base, simplified),
                definitions: Vec::new(),
            }),
            Some("dd") => {
                let definition = ReaderDefinitionListDefinition {
                    blocks: blocks_from_children(&child.children.borrow(), base, simplified),
                };
                if let Some(item) = items.last_mut() {
                    item.definitions.push(definition);
                } else {
                    items.push(ReaderDefinitionListItem {
                        term: Vec::new(),
                        definitions: vec![definition],
                    });
                }
            }
            Some("dl") => {}
            _ => collect_definition_list_items(child, base, simplified, items),
        }
    }
}

fn table_blocks(node: &Handle, base: Option<&url::Url>, simplified: &mut bool) -> Vec<ReaderBlock> {
    let mut blocks = Vec::new();
    collect_table_blocks(node, base, simplified, &mut blocks);
    blocks
}

fn collect_table_blocks(
    node: &Handle,
    base: Option<&url::Url>,
    simplified: &mut bool,
    blocks: &mut Vec<ReaderBlock>,
) {
    if matches!(element_tag(node).as_deref(), Some(tag) if IGNORED.contains(&tag)) {
        return;
    }
    if matches!(&node.data, NodeData::Text { .. }) {
        push_text_block(blocks, inline_node(node, base));
        return;
    }
    if element_tag(node).as_deref() == Some("a") {
        let mut inline = Vec::new();
        append_inline_with_images(blocks, &mut inline, node, base, simplified);
        flush_inline(blocks, &mut inline);
        return;
    }
    if element_tag(node).as_deref() == Some("img") {
        if let Some(image) = image_block(node, None, base) {
            blocks.push(image);
        }
        return;
    }
    if element_tag(node).as_deref() == Some("caption") {
        blocks.extend(blocks_from_children(
            &node.children.borrow(),
            base,
            simplified,
        ));
        return;
    }
    if element_tag(node).as_deref() == Some("tr") {
        let mut row_inlines = Vec::new();
        let mut images = Vec::new();
        let cells: Vec<Handle> = node
            .children
            .borrow()
            .iter()
            .filter(|child| matches!(element_tag(child).as_deref(), Some("th" | "td")))
            .cloned()
            .collect();
        for (index, cell) in cells.iter().enumerate() {
            if index > 0 {
                append_inlines(
                    &mut row_inlines,
                    vec![ReaderInline::Text { text: " | ".into() }],
                );
            }
            let cell_inlines = inlines(cell, base);
            append_inlines(&mut row_inlines, cell_inlines);
            images.extend(table_images(cell, base));
        }
        if !cells.is_empty() {
            blocks.push(ReaderBlock::Paragraph {
                inlines: row_inlines,
            });
        }
        blocks.extend(images);
        return;
    }
    for child in node.children.borrow().iter() {
        collect_table_blocks(child, base, simplified, blocks);
    }
}

fn content_blocks(
    node: &Handle,
    base: Option<&url::Url>,
    simplified: &mut bool,
) -> Vec<ReaderBlock> {
    let mut blocks = Vec::new();
    let mut inline = Vec::new();
    for child in node.children.borrow().iter() {
        if element_tag(child).as_deref() == Some("img") {
            flush_inline(&mut blocks, &mut inline);
            if let Some(image) = image_block(child, None, base) {
                blocks.push(image);
            }
        } else {
            append_inline_with_images(&mut blocks, &mut inline, child, base, simplified);
        }
    }
    flush_inline(&mut blocks, &mut inline);
    blocks
}

fn append_inline_with_images(
    blocks: &mut Vec<ReaderBlock>,
    inline: &mut Vec<ReaderInline>,
    node: &Handle,
    base: Option<&url::Url>,
    simplified: &mut bool,
) {
    let images = table_images(node, base);
    if images.is_empty() {
        append_inlines(inline, inline_node(node, base));
        return;
    }

    // Inline wrappers cannot own Image blocks in the shared model. Preserve
    // their text and linked images as adjacent blocks and expose the simplified
    // ordering instead of silently dropping the images.
    flush_inline(blocks, inline);
    append_inlines(inline, inline_node(node, base));
    flush_inline(blocks, inline);
    *simplified = true;
    blocks.extend(images);
}

fn image_block(
    node: &Handle,
    link: Option<String>,
    base: Option<&url::Url>,
) -> Option<ReaderBlock> {
    image_url(node, base).map(|url| ReaderBlock::Image {
        url,
        alt: attr(node, "alt"),
        link,
    })
}

fn inlines(node: &Handle, base: Option<&url::Url>) -> Vec<ReaderInline> {
    let mut out = Vec::new();
    for child in node.children.borrow().iter() {
        append_inlines(&mut out, inline_node(child, base));
    }
    out
}

fn inline_node(node: &Handle, base: Option<&url::Url>) -> Vec<ReaderInline> {
    match &node.data {
        NodeData::Text { contents } => vec![ReaderInline::Text {
            text: contents.borrow().to_string(),
        }],
        NodeData::Element { name, .. } => match name.local.as_ref() {
            tag if IGNORED.contains(&tag) || tag == "img" => vec![],
            "br" => vec![ReaderInline::Text { text: "\n".into() }],
            "strong" | "b" => vec![ReaderInline::Bold {
                inlines: inlines(node, base),
            }],
            "em" | "i" => vec![ReaderInline::Italic {
                inlines: inlines(node, base),
            }],
            "del" | "s" | "strike" => vec![ReaderInline::Strikethrough {
                inlines: inlines(node, base),
            }],
            "code" => vec![ReaderInline::Code {
                text: text_content(node),
            }],
            "a" => {
                let children = inlines(node, base);
                match resolved_attr(node, "href", base) {
                    Some(url) => vec![ReaderInline::Link {
                        url,
                        inlines: children,
                    }],
                    None => children,
                }
            }
            _ => inlines(node, base),
        },
        _ => inlines(node, base),
    }
}

fn project_blocks(blocks: Vec<ReaderBlock>, mode: DetailRenderingMode) -> Vec<ReaderBlock> {
    blocks
        .into_iter()
        .filter_map(|block| match block {
            ReaderBlock::Image { .. } if mode == DetailRenderingMode::TextOnly => None,
            ReaderBlock::Paragraph { inlines } => Some(ReaderBlock::Paragraph {
                inlines: project_inlines(inlines, mode),
            }),
            ReaderBlock::Heading { level, inlines } => Some(ReaderBlock::Heading {
                level,
                inlines: project_inlines(inlines, mode),
            }),
            ReaderBlock::List { ordered, items } => Some(ReaderBlock::List {
                ordered,
                items: items
                    .into_iter()
                    .map(|item| ReaderListItem {
                        blocks: project_blocks(item.blocks, mode),
                        task_list_checked: item.task_list_checked,
                    })
                    .collect(),
            }),
            ReaderBlock::Quote { blocks } => Some(ReaderBlock::Quote {
                blocks: project_blocks(blocks, mode),
            }),
            ReaderBlock::DefinitionList { items } => Some(ReaderBlock::DefinitionList {
                items: items
                    .into_iter()
                    .map(|item| ReaderDefinitionListItem {
                        term: project_blocks(item.term, mode),
                        definitions: item
                            .definitions
                            .into_iter()
                            .map(|definition| ReaderDefinitionListDefinition {
                                blocks: project_blocks(definition.blocks, mode),
                            })
                            .collect(),
                    })
                    .collect(),
            }),
            other => Some(other),
        })
        .collect()
}

fn project_inlines(inlines: Vec<ReaderInline>, mode: DetailRenderingMode) -> Vec<ReaderInline> {
    if mode == DetailRenderingMode::Rendered {
        return inlines;
    }
    let mut projected = Vec::new();
    for inline in inlines {
        match inline {
            ReaderInline::Text { .. } => projected.push(inline),
            ReaderInline::Bold { inlines }
            | ReaderInline::Italic { inlines }
            | ReaderInline::Strikethrough { inlines } => {
                append_inlines(&mut projected, project_inlines(inlines, mode));
            }
            ReaderInline::Code { text } => {
                append_inlines(&mut projected, vec![ReaderInline::Text { text }])
            }
            ReaderInline::Link { inlines, .. } => {
                append_inlines(&mut projected, project_inlines(inlines, mode));
            }
        }
    }
    projected
}

fn truncate(blocks: Vec<ReaderBlock>, limit: u32) -> (Vec<ReaderBlock>, bool) {
    let mut remaining = limit as usize;
    let mut result = Vec::new();
    for block in blocks {
        if remaining == 0 {
            return (result, true);
        }
        let count = block_text_len(&block);
        if count <= remaining {
            remaining -= count;
            result.push(block);
            continue;
        }
        if remaining > 0
            && let Some(block) = truncate_block(block, remaining)
        {
            result.push(block);
        }
        return (result, true);
    }
    (result, false)
}

fn truncate_block(block: ReaderBlock, limit: usize) -> Option<ReaderBlock> {
    match block {
        ReaderBlock::Paragraph { inlines } => {
            truncate_inlines(inlines, limit).map(|inlines| ReaderBlock::Paragraph { inlines })
        }
        ReaderBlock::Heading { level, inlines } => {
            truncate_inlines(inlines, limit).map(|inlines| ReaderBlock::Heading { level, inlines })
        }
        ReaderBlock::CodeBlock { text } => Some(ReaderBlock::CodeBlock {
            text: cut_text(&text, limit),
        }),
        ReaderBlock::Quote { blocks } => {
            let (blocks, _) = truncate(blocks, limit as u32);
            (!blocks.is_empty()).then_some(ReaderBlock::Quote { blocks })
        }
        ReaderBlock::List { ordered, items } => {
            let mut remaining = limit;
            let mut kept = Vec::new();
            for item in items {
                let count: usize = item.blocks.iter().map(block_text_len).sum();
                if count <= remaining {
                    remaining -= count;
                    kept.push(item);
                } else {
                    let task_list_checked = item.task_list_checked;
                    let (blocks, _) = truncate(item.blocks, remaining as u32);
                    if !blocks.is_empty() {
                        kept.push(ReaderListItem {
                            blocks,
                            task_list_checked,
                        });
                    }
                    break;
                }
            }
            (!kept.is_empty()).then_some(ReaderBlock::List {
                ordered,
                items: kept,
            })
        }
        ReaderBlock::DefinitionList { items } => truncate_definition_list(items, limit)
            .map(|items| ReaderBlock::DefinitionList { items }),
        other => Some(other),
    }
}

fn truncate_definition_list(
    items: Vec<ReaderDefinitionListItem>,
    limit: usize,
) -> Option<Vec<ReaderDefinitionListItem>> {
    let mut remaining = limit;
    let mut kept = Vec::new();
    for item in items {
        let count: usize = item.term.iter().map(block_text_len).sum::<usize>()
            + item
                .definitions
                .iter()
                .flat_map(|definition| &definition.blocks)
                .map(block_text_len)
                .sum::<usize>();
        if count <= remaining {
            remaining -= count;
            kept.push(item);
            continue;
        }

        let (term, term_was_truncated) = truncate(item.term, remaining as u32);
        let used: usize = term.iter().map(block_text_len).sum();
        remaining = remaining.saturating_sub(used);
        let definitions = if term_was_truncated || remaining == 0 {
            Vec::new()
        } else {
            truncate_definitions(item.definitions, remaining as u32).0
        };
        if !term.is_empty() || !definitions.is_empty() {
            kept.push(ReaderDefinitionListItem { term, definitions });
        }
        break;
    }
    (!kept.is_empty()).then_some(kept)
}

fn truncate_definitions(
    definitions: Vec<ReaderDefinitionListDefinition>,
    limit: u32,
) -> (Vec<ReaderDefinitionListDefinition>, bool) {
    let mut remaining = limit as usize;
    let mut result = Vec::new();
    for definition in definitions {
        if remaining == 0 {
            return (result, true);
        }
        let count: usize = definition.blocks.iter().map(block_text_len).sum();
        if count <= remaining {
            remaining -= count;
            result.push(definition);
            continue;
        }
        if remaining > 0 {
            let (blocks, _) = truncate(definition.blocks, remaining as u32);
            if !blocks.is_empty() {
                result.push(ReaderDefinitionListDefinition { blocks });
            }
        }
        return (result, true);
    }
    (result, false)
}

fn truncate_inlines(inlines: Vec<ReaderInline>, limit: usize) -> Option<Vec<ReaderInline>> {
    let mut remaining = limit;
    let mut result = Vec::new();
    for inline in inlines {
        let count = inline_text_len(&inline);
        if count <= remaining {
            remaining -= count;
            result.push(inline);
            continue;
        }
        if remaining > 0 {
            result.push(truncate_inline(inline, remaining));
        }
        break;
    }
    (!result.is_empty()).then_some(result)
}

fn truncate_inline(inline: ReaderInline, limit: usize) -> ReaderInline {
    match inline {
        ReaderInline::Text { text } => ReaderInline::Text {
            text: cut_text(&text, limit),
        },
        ReaderInline::Code { text } => ReaderInline::Code {
            text: cut_text(&text, limit),
        },
        ReaderInline::Bold { inlines } => ReaderInline::Bold {
            inlines: truncate_inlines(inlines, limit).unwrap_or_default(),
        },
        ReaderInline::Italic { inlines } => ReaderInline::Italic {
            inlines: truncate_inlines(inlines, limit).unwrap_or_default(),
        },
        ReaderInline::Link { url, inlines } => ReaderInline::Link {
            url,
            inlines: truncate_inlines(inlines, limit).unwrap_or_default(),
        },
        ReaderInline::Strikethrough { inlines } => ReaderInline::Strikethrough {
            inlines: truncate_inlines(inlines, limit).unwrap_or_default(),
        },
    }
}

fn block_text_len(block: &ReaderBlock) -> usize {
    match block {
        ReaderBlock::Paragraph { inlines } | ReaderBlock::Heading { inlines, .. } => {
            inlines.iter().map(inline_text_len).sum()
        }
        ReaderBlock::List { items, .. } => items
            .iter()
            .flat_map(|item| &item.blocks)
            .map(block_text_len)
            .sum(),
        ReaderBlock::Quote { blocks } => blocks.iter().map(block_text_len).sum(),
        ReaderBlock::CodeBlock { text } => text.chars().count(),
        ReaderBlock::DefinitionList { items } => items
            .iter()
            .map(|item| {
                item.term.iter().map(block_text_len).sum::<usize>()
                    + item
                        .definitions
                        .iter()
                        .flat_map(|definition| &definition.blocks)
                        .map(block_text_len)
                        .sum::<usize>()
            })
            .sum(),
        ReaderBlock::Image { .. }
        | ReaderBlock::HorizontalRule
        | ReaderBlock::ExternalContent { .. } => 0,
    }
}

fn inline_text_len(inline: &ReaderInline) -> usize {
    match inline {
        ReaderInline::Text { text } | ReaderInline::Code { text } => text.chars().count(),
        ReaderInline::Bold { inlines }
        | ReaderInline::Italic { inlines }
        | ReaderInline::Link { inlines, .. }
        | ReaderInline::Strikethrough { inlines } => inlines.iter().map(inline_text_len).sum(),
    }
}

fn cut_text(text: &str, limit: usize) -> String {
    let exact: String = text.chars().take(limit).collect();
    if exact.chars().count() == text.chars().count() {
        return exact;
    }
    match exact.rsplit_once(char::is_whitespace) {
        Some((before, _)) => before.trim_end().into(),
        None => exact,
    }
}

fn flush_inline(blocks: &mut Vec<ReaderBlock>, inline: &mut Vec<ReaderInline>) {
    if !inline.is_empty() {
        push_text_block(blocks, std::mem::take(inline));
    }
}
fn push_text_block(blocks: &mut Vec<ReaderBlock>, inlines: Vec<ReaderInline>) {
    if !inline_text(&inlines).trim().is_empty() {
        blocks.push(ReaderBlock::Paragraph { inlines });
    }
}
fn append_inlines(out: &mut Vec<ReaderInline>, mut added: Vec<ReaderInline>) {
    if let (Some(ReaderInline::Text { text: left }), Some(ReaderInline::Text { text: right })) =
        (out.last_mut(), added.first_mut())
    {
        left.push_str(right);
        added.remove(0);
    }
    out.extend(added);
}
fn inline_text(inlines: &[ReaderInline]) -> String {
    inlines
        .iter()
        .map(|inline| match inline {
            ReaderInline::Text { text } | ReaderInline::Code { text } => text.clone(),
            ReaderInline::Bold { inlines }
            | ReaderInline::Italic { inlines }
            | ReaderInline::Link { inlines, .. }
            | ReaderInline::Strikethrough { inlines } => inline_text(inlines),
        })
        .collect()
}
fn text_block(text: &str) -> Vec<ReaderBlock> {
    (!text.trim().is_empty())
        .then_some(ReaderBlock::Paragraph {
            inlines: vec![ReaderInline::Text { text: text.into() }],
        })
        .into_iter()
        .collect()
}
fn text_content(node: &Handle) -> String {
    inline_text(&inlines(node, None))
}
fn element_tag(node: &Handle) -> Option<String> {
    match &node.data {
        NodeData::Element { name, .. } => Some(name.local.to_string()),
        _ => None,
    }
}
fn image_child(node: &Handle) -> Option<Handle> {
    node.children
        .borrow()
        .iter()
        .find(|child| element_tag(child).as_deref() == Some("img"))
        .cloned()
}
fn has_block_child(node: &Handle) -> bool {
    node.children.borrow().iter().any(|child| {
        matches!(
            element_tag(child).as_deref(),
            Some(
                "p" | "h1"
                    | "h2"
                    | "h3"
                    | "h4"
                    | "h5"
                    | "h6"
                    | "img"
                    | "ul"
                    | "ol"
                    | "dl"
                    | "blockquote"
                    | "pre"
                    | "hr"
                    | "iframe"
                    | "embed"
                    | "object"
                    | "video"
                    | "audio"
                    | "table"
            )
        )
    })
}
fn table_images(node: &Handle, base: Option<&url::Url>) -> Vec<ReaderBlock> {
    let mut images = Vec::new();
    collect_table_images(node, None, base, &mut images);
    images
}
fn collect_table_images(
    node: &Handle,
    enclosing_link: Option<String>,
    base: Option<&url::Url>,
    images: &mut Vec<ReaderBlock>,
) {
    if matches!(element_tag(node).as_deref(), Some(tag) if IGNORED.contains(&tag)) {
        return;
    }
    let link = if element_tag(node).as_deref() == Some("a") {
        resolved_attr(node, "href", base).or(enclosing_link)
    } else {
        enclosing_link
    };
    if element_tag(node).as_deref() == Some("img") {
        if let Some(image) = image_block(node, link, base) {
            images.push(image);
        }
        return;
    }
    for child in node.children.borrow().iter() {
        collect_table_images(child, link.clone(), base, images);
    }
}
fn attr(node: &Handle, key: &str) -> Option<String> {
    match &node.data {
        NodeData::Element { attrs, .. } => attrs
            .borrow()
            .iter()
            .find(|attribute| <_ as AsRef<str>>::as_ref(&attribute.name.local) == key)
            .map(|attribute| attribute.value.trim().to_string())
            .filter(|value| !value.is_empty()),
        _ => None,
    }
}
fn has_attr(node: &Handle, key: &str) -> bool {
    match &node.data {
        NodeData::Element { attrs, .. } => attrs
            .borrow()
            .iter()
            .any(|attribute| <_ as AsRef<str>>::as_ref(&attribute.name.local) == key),
        _ => false,
    }
}
fn resolved_attr(node: &Handle, key: &str, base: Option<&url::Url>) -> Option<String> {
    let value = attr(node, key)?;
    if value.to_ascii_lowercase().starts_with("data:") {
        return None;
    }
    url::Url::parse(&value)
        .or_else(|_| {
            base.ok_or(url::ParseError::RelativeUrlWithoutBase)
                .and_then(|base| base.join(&value))
        })
        .ok()
        .filter(|url| matches!(url.scheme(), "http" | "https"))
        .map(|url| url.to_string())
}
fn image_url(node: &Handle, base: Option<&url::Url>) -> Option<String> {
    ["data-src", "data-original", "src"]
        .into_iter()
        .find_map(|key| resolved_attr(node, key, base))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn text_of_blocks(blocks: &[ReaderBlock]) -> String {
        blocks
            .iter()
            .map(|block| match block {
                ReaderBlock::Paragraph { inlines } | ReaderBlock::Heading { inlines, .. } => {
                    inline_text(inlines)
                }
                ReaderBlock::List { items, .. } => items
                    .iter()
                    .map(|item| text_of_blocks(&item.blocks))
                    .collect::<Vec<_>>()
                    .join("\n"),
                ReaderBlock::DefinitionList { items } => items
                    .iter()
                    .map(|item| {
                        let definitions = item
                            .definitions
                            .iter()
                            .map(|definition| text_of_blocks(&definition.blocks))
                            .collect::<Vec<_>>()
                            .join("\n");
                        format!("{}\n{}", text_of_blocks(&item.term), definitions)
                    })
                    .collect::<Vec<_>>()
                    .join("\n"),
                ReaderBlock::Quote { blocks } => text_of_blocks(blocks),
                ReaderBlock::CodeBlock { text } => text.clone(),
                ReaderBlock::ExternalContent { url, label } => {
                    label.clone().unwrap_or_else(|| url.clone())
                }
                ReaderBlock::Image { .. } | ReaderBlock::HorizontalRule => String::new(),
            })
            .collect::<Vec<_>>()
            .join("\n")
    }

    #[test]
    fn metadata_and_heading_attributes_do_not_leak_into_reader() {
        for content in ["---\ntitle: hidden\n---\n", "+++\ntitle: hidden\n+++\n"] {
            let document = parse(content, "https://example.test/post");
            assert!(document.blocks.is_empty());
            assert!(!document.has_simplified_content);
        }

        let document = parse(
            "---\ntitle: hidden\n---\n\n# Visible {#ident .large key=value}\n\nBody",
            "https://example.test/post",
        );
        assert_eq!(document.blocks.len(), 2);
        assert!(!document.has_simplified_content);
        assert!(matches!(
            &document.blocks[0],
            ReaderBlock::Heading { level: 1, inlines } if inline_text(inlines) == "Visible"
        ));
        assert!(matches!(
            &document.blocks[1],
            ReaderBlock::Paragraph { inlines } if inline_text(inlines) == "Body"
        ));
        let text = text_of_blocks(&document.blocks);
        for hidden in ["hidden", "ident", "large", "key=value"] {
            assert!(!text.contains(hidden));
        }

        let unclosed = parse("---\ntitle: visible\n", "https://example.test/post");
        assert!(text_of_blocks(&unclosed.blocks).contains("title: visible"));
    }

    #[test]
    fn strikethrough_preserves_nested_semantics_projection_and_images() {
        let content = "Before ~~deleted **bold** [link](/target)~~ after\n\n~~![Alt](/image.jpg)~~";
        let document = parse(content, "https://example.test/post");
        assert!(document.has_simplified_content);
        let ReaderBlock::Paragraph { inlines } = &document.blocks[0] else {
            panic!("expected paragraph");
        };
        let strikethrough = inlines
            .iter()
            .find_map(|inline| match inline {
                ReaderInline::Strikethrough { inlines } => Some(inlines),
                _ => None,
            })
            .expect("expected strikethrough");
        assert!(
            strikethrough
                .iter()
                .any(|inline| matches!(inline, ReaderInline::Bold { .. }))
        );
        assert!(strikethrough.iter().any(|inline| matches!(
            inline,
            ReaderInline::Link { url, .. } if url == "https://example.test/target"
        )));
        assert!(document.blocks.iter().any(|block| matches!(
            block,
            ReaderBlock::Image { url, .. } if url == "https://example.test/image.jpg"
        )));

        let text_only = project(
            parse(content, "https://example.test/post"),
            DetailRenderingMode::TextOnly,
            None,
        );
        assert_eq!(text_only.blocks.len(), 1);
        assert!(matches!(
            &text_only.blocks[0],
            ReaderBlock::Paragraph { inlines }
                if inline_text(inlines) == "Before deleted bold link after"
                    && inlines.iter().all(|inline| matches!(inline, ReaderInline::Text { .. }))
        ));

        let with_fallback = project_with_fallback_image(
            parse(content, "https://example.test/post"),
            DetailRenderingMode::Rendered,
            None,
            Some("https://images.test/fallback.jpg"),
        );
        assert_eq!(
            with_fallback
                .blocks
                .iter()
                .filter(|block| matches!(block, ReaderBlock::Image { .. }))
                .count(),
            1
        );
        assert!(!format!("{:?}", with_fallback.blocks).contains("fallback.jpg"));

        let truncated = project(
            parse("Before ~~deleted~~ after", "https://example.test/post"),
            DetailRenderingMode::Rendered,
            Some(9),
        );
        assert!(truncated.was_truncated);
        assert!(matches!(
            &truncated.blocks[0],
            ReaderBlock::Paragraph { inlines }
                if inlines.iter().any(|inline| matches!(inline, ReaderInline::Strikethrough { .. }))
        ));
    }

    #[test]
    fn pipe_tables_flatten_rows_without_losing_cells_links_or_images() {
        let content = "| Left | Middle | Right |\n| --- | --- | --- |\n| **A** | ![Alt](/image.jpg) | [C](/c) |";
        let document = parse(content, "https://example.test/post");
        assert!(document.has_simplified_content);
        assert_eq!(document.blocks.len(), 3);
        assert!(matches!(
            &document.blocks[0],
            ReaderBlock::Paragraph { inlines } if inline_text(inlines) == "Left | Middle | Right"
        ));
        assert!(matches!(
            &document.blocks[1],
            ReaderBlock::Paragraph { inlines }
                if inline_text(inlines) == "A |  | C"
                    && inlines.iter().any(|inline| matches!(inline, ReaderInline::Bold { .. }))
                    && inlines.iter().any(|inline| matches!(inline, ReaderInline::Link { url, .. } if url == "https://example.test/c"))
        ));
        assert!(matches!(
            &document.blocks[2],
            ReaderBlock::Image { url, alt: Some(alt), .. }
                if url == "https://example.test/image.jpg" && alt == "Alt"
        ));

        let text_only = project(
            parse(content, "https://example.test/post"),
            DetailRenderingMode::TextOnly,
            None,
        );
        assert_eq!(text_only.blocks.len(), 2);
        assert!(!contains_image(&text_only.blocks));
        assert!(text_only.blocks.iter().all(|block| matches!(
            block,
            ReaderBlock::Paragraph { inlines }
                if inlines.iter().all(|inline| matches!(inline, ReaderInline::Text { .. }))
        )));

        let truncated = project(
            parse(content, "https://example.test/post"),
            DetailRenderingMode::Rendered,
            Some(10),
        );
        assert!(truncated.was_truncated);
        assert!(block_text_len(&truncated.blocks[0]) <= 10);
    }

    #[test]
    fn table_fallback_preserves_empty_and_image_only_rows() {
        let empty = parse(
            "| A | B |\n| --- | --- |\n|   |   |",
            "https://example.test/post",
        );
        assert_eq!(empty.blocks.len(), 2);
        assert!(matches!(
            &empty.blocks[1],
            ReaderBlock::Paragraph { inlines } if inline_text(inlines) == " | "
        ));

        let image_only = parse(
            "| A | B | C |\n| --- | --- | --- |\n|  | ![Alt](/image.jpg) |  |",
            "https://example.test/post",
        );
        assert_eq!(image_only.blocks.len(), 3);
        assert!(matches!(
            &image_only.blocks[1],
            ReaderBlock::Paragraph { inlines } if inline_text(inlines) == " |  | "
        ));
        assert!(matches!(
            &image_only.blocks[2],
            ReaderBlock::Image { url, .. } if url == "https://example.test/image.jpg"
        ));
    }

    #[test]
    fn table_captions_and_orphan_images_survive_the_text_fallback() {
        let document = parse(
            "<table><caption>Cap <strong>Caption</strong></caption><img src=\"/orphan.jpg\" alt=\"Orphan\"><tr><td>Cell</td></tr></table>",
            "https://example.test/post",
        );
        assert!(document.has_simplified_content);
        let text = text_of_blocks(&document.blocks);
        assert!(text.contains("Cap Caption"));
        assert!(text.contains("Cell"));
        assert!(contains_image(&document.blocks));
        assert!(format!("{:?}", document.blocks).contains("https://example.test/orphan.jpg"));
    }

    #[test]
    fn definition_lists_preserve_terms_and_individual_definitions() {
        let tight = parse(
            "apple\n:   red fruit\n:   computer **company**\n\norange\n:   orange fruit\n:   telecom company",
            "https://example.test/post",
        );
        let ReaderBlock::DefinitionList { items } = &tight.blocks[0] else {
            panic!("expected definition list");
        };
        assert_eq!(items.len(), 2);
        assert_eq!(items[0].definitions.len(), 2);
        assert_eq!(items[1].definitions.len(), 2);
        assert_eq!(text_of_blocks(&items[0].term).trim(), "apple");
        assert_eq!(
            text_of_blocks(&items[0].definitions[0].blocks).trim(),
            "red fruit"
        );
        assert_eq!(
            text_of_blocks(&items[0].definitions[1].blocks).trim(),
            "computer company"
        );
        assert_eq!(text_of_blocks(&items[1].term).trim(), "orange");
        assert!(items[0].definitions[1].blocks.iter().any(|block| {
            matches!(block, ReaderBlock::Paragraph { inlines } if inlines.iter().any(|inline| matches!(inline, ReaderInline::Bold { .. })))
        }));

        let loose = parse(
            "apple\n\n:   red fruit\n\n:   computer company",
            "https://example.test/post",
        );
        let ReaderBlock::DefinitionList { items } = &loose.blocks[0] else {
            panic!("expected definition list");
        };
        assert_eq!(items.len(), 1);
        assert_eq!(items[0].definitions.len(), 2);
        assert_eq!(
            text_of_blocks(&items[0].definitions[0].blocks).trim(),
            "red fruit"
        );
        assert_eq!(
            text_of_blocks(&items[0].definitions[1].blocks).trim(),
            "computer company"
        );
    }

    #[test]
    fn definition_list_images_are_preserved_and_omitted_in_text_only() {
        let content = "<dl><dt>Term <img src=\"/term.jpg\" alt=\"Term image\"></dt><dd>Definition <img src=\"/definition.jpg\" alt=\"Definition image\"></dd></dl>";
        let document = parse(content, "https://example.test/post");
        assert!(contains_image(&document.blocks));
        let debug = format!("{:?}", document.blocks);
        assert!(debug.contains("https://example.test/term.jpg"));
        assert!(debug.contains("https://example.test/definition.jpg"));

        let text_only = project(
            parse(content, "https://example.test/post"),
            DetailRenderingMode::TextOnly,
            None,
        );
        assert!(!contains_image(&text_only.blocks));
        let text = text_of_blocks(&text_only.blocks);
        assert!(text.contains("Term"));
        assert!(text.contains("Definition"));
    }

    #[test]
    fn definition_list_truncation_shares_one_budget_across_terms_and_definitions() {
        let document = project(
            parse(
                "apple\n:   red fruit\n:   computer company\n\norange\n:   orange fruit",
                "https://example.test/post",
            ),
            DetailRenderingMode::Rendered,
            Some(10),
        );
        assert!(document.was_truncated);
        let ReaderBlock::DefinitionList { items } = &document.blocks[0] else {
            panic!("expected definition list");
        };
        assert_eq!(items.len(), 1);
        assert_eq!(items[0].definitions.len(), 1);
        assert_eq!(text_of_blocks(&items[0].term).trim(), "apple");
        assert_eq!(
            text_of_blocks(&items[0].definitions[0].blocks).trim(),
            "red"
        );
    }

    #[test]
    fn task_lists_preserve_checked_unchecked_mixed_and_loose_items() {
        for content in [
            "- [ ] foo\n- [x] bar\n- plain",
            "* [ ] foo\n\n* [x] bar\n\n* plain",
        ] {
            let document = parse(content, "https://example.test/post");
            let ReaderBlock::List {
                ordered: false,
                items,
            } = &document.blocks[0]
            else {
                panic!("expected unordered list");
            };
            assert_eq!(items.len(), 3);
            assert_eq!(items[0].task_list_checked, Some(false));
            assert_eq!(items[1].task_list_checked, Some(true));
            assert_eq!(items[2].task_list_checked, None);
            for (item, expected) in items.iter().zip(["foo", "bar", "plain"]) {
                assert_eq!(text_of_blocks(&item.blocks).trim(), expected);
            }

            let text_only = project(
                parse(content, "https://example.test/post"),
                DetailRenderingMode::TextOnly,
                None,
            );
            let ReaderBlock::List { items, .. } = &text_only.blocks[0] else {
                panic!("expected projected list");
            };
            assert_eq!(items[0].task_list_checked, Some(false));
            assert_eq!(items[1].task_list_checked, Some(true));
            assert_eq!(items[2].task_list_checked, None);
        }

        let ordered = parse("1. [ ] foo\n2. [x] bar", "https://example.test/post");
        assert!(matches!(
            &ordered.blocks[0],
            ReaderBlock::List { ordered: true, items }
                if items[0].task_list_checked == Some(false)
                    && items[1].task_list_checked == Some(true)
        ));
    }

    #[test]
    fn task_list_state_does_not_leak_from_nested_lists_and_empty_tasks_survive() {
        let document = parse(
            "- parent\n  - [x] child\n- [ ] sibling",
            "https://example.test/post",
        );
        let ReaderBlock::List { items, .. } = &document.blocks[0] else {
            panic!("expected list");
        };
        assert_eq!(items.len(), 2);
        assert_eq!(items[0].task_list_checked, None);
        assert_eq!(items[1].task_list_checked, Some(false));
        let nested = items[0]
            .blocks
            .iter()
            .find_map(|block| match block {
                ReaderBlock::List { items, .. } => Some(items),
                _ => None,
            })
            .expect("expected nested list");
        assert_eq!(nested[0].task_list_checked, Some(true));

        let empty = parse("* [ ] \n", "https://example.test/post");
        assert!(matches!(
            &empty.blocks[0],
            ReaderBlock::List { items, .. }
                if items.len() == 1 && items[0].task_list_checked == Some(false)
        ));
    }

    #[test]
    fn task_list_state_survives_partial_truncation_and_html_maps_only_read_only_inputs() {
        let parsed = parse("- [x] alpha\n- [ ] beta", "https://example.test/post");
        let first_count = match &parsed.blocks[0] {
            ReaderBlock::List { items, .. } => {
                items[0].blocks.iter().map(block_text_len).sum::<usize>() as u32
            }
            _ => panic!("expected list"),
        };
        let truncated = project(parsed, DetailRenderingMode::Rendered, Some(first_count + 1));
        assert!(truncated.was_truncated);
        let ReaderBlock::List { items, .. } = &truncated.blocks[0] else {
            panic!("expected truncated list");
        };
        assert_eq!(items.len(), 2);
        assert_eq!(items[0].task_list_checked, Some(true));
        assert_eq!(items[1].task_list_checked, Some(false));

        let html = parse(
            "<ul><li><input type=\"checkbox\" checked>Enabled</li><li><input disabled type=\"checkbox\" checked>Readonly</li></ul>",
            "https://example.test/post",
        );
        assert!(matches!(
            &html.blocks[0],
            ReaderBlock::List { items, .. }
                if items[0].task_list_checked == None
                    && items[1].task_list_checked == Some(true)
        ));
    }

    #[test]
    fn top_level_links_with_block_children_keep_block_structure() {
        let document = parse(
            "<a href=\"/target\"><p>First</p><p>Second</p></a>",
            "https://example.test/post",
        );

        assert_eq!(document.blocks.len(), 2);
        assert!(matches!(
            &document.blocks[0],
            ReaderBlock::Paragraph { inlines } if inline_text(inlines) == "First"
        ));
        assert!(matches!(
            &document.blocks[1],
            ReaderBlock::Paragraph { inlines } if inline_text(inlines) == "Second"
        ));
    }

    #[test]
    fn linked_image_subtrees_keep_captions_and_every_image() {
        for content in [
            "<p><a href=\"/target\"><img src=\"/one.jpg\">caption<img src=\"/two.jpg\"></a></p>",
            "<a href=\"/target\"><img src=\"/one.jpg\">caption<img src=\"/two.jpg\"></a>",
            "<table><caption><a href=\"/target\"><img src=\"/one.jpg\">caption<img src=\"/two.jpg\"></a></caption><tr><td>Cell</td></tr></table>",
            "<table><tr><td><a href=\"/target\"><img src=\"/one.jpg\">caption<img src=\"/two.jpg\"></a></td></tr></table>",
        ] {
            let document = parse(content, "https://example.test/post");
            assert!(document.has_simplified_content);
            let debug = format!("{:?}", document.blocks);
            assert!(debug.contains("caption"));
            assert!(debug.contains("https://example.test/one.jpg"));
            assert!(debug.contains("https://example.test/two.jpg"));
            assert!(debug.contains("https://example.test/target"));
            assert!(text_of_blocks(&document.blocks).contains("caption"));

            let text_only = project(
                parse(content, "https://example.test/post"),
                DetailRenderingMode::TextOnly,
                None,
            );
            assert!(!contains_image(&text_only.blocks));
            assert!(text_of_blocks(&text_only.blocks).contains("caption"));
        }
    }

    #[test]
    fn ignored_subtrees_do_not_leak_images_or_block_fallback() {
        let document = parse(
            "<p><span><canvas><img src=\"/bad.jpg\"></canvas><form><img src=\"/form.jpg\"></form></span></p>",
            "https://example.test/post",
        );
        assert!(!contains_image(&document.blocks));
        let debug = format!("{:?}", document.blocks);
        assert!(!debug.contains("bad.jpg"));
        assert!(!debug.contains("form.jpg"));

        let projected = project_with_fallback_image(
            document,
            DetailRenderingMode::Rendered,
            None,
            Some("https://images.test/fallback.jpg"),
        );
        assert!(matches!(
            &projected.blocks[0],
            ReaderBlock::Image { url, .. } if url == "https://images.test/fallback.jpg"
        ));
    }

    #[test]
    fn parser_preserves_supported_semantics_and_simplifies_embeds() {
        let document = parse(
            "<h2>Title <em>here</em></h2><p>A <strong>bold</strong> <a href=\"/link\">link</a>.</p><a href=\"/original\"><img src=\"/image.jpg\" alt=\"Image\"></a><ol><li>One<ul><li>Nested</li></ul></li></ol><blockquote><p>Quote</p></blockquote><pre>let x = 1;</pre><hr><iframe src=\"https://embed.test/x\"></iframe>",
            "https://example.test/post",
        );
        assert!(document.has_simplified_content);
        assert!(matches!(
            document.blocks[0],
            ReaderBlock::Heading { level: 2, .. }
        ));
        assert!(
            matches!(document.blocks[2], ReaderBlock::Image { ref url, link: Some(ref link), .. } if url == "https://example.test/image.jpg" && link == "https://example.test/original")
        );
        assert!(matches!(
            document.blocks[3],
            ReaderBlock::List { ordered: true, .. }
        ));
        assert!(matches!(document.blocks[4], ReaderBlock::Quote { .. }));
        assert!(matches!(document.blocks[5], ReaderBlock::CodeBlock { .. }));
        assert!(matches!(document.blocks[6], ReaderBlock::HorizontalRule));
        assert!(matches!(
            document.blocks[7],
            ReaderBlock::ExternalContent { .. }
        ));
    }

    #[test]
    fn commonmark_blocks_use_the_existing_semantic_model() {
        let document = parse(
            "# Heading\n\nParagraph.\n\n- One\n- Two\n\n> Quote\n\n```rust\nlet x = 1;\n```\n\n---\n\n![Alt](/image.jpg)",
            "https://example.test/post",
        );

        assert_eq!(document.blocks.len(), 7);
        assert!(matches!(
            document.blocks[0],
            ReaderBlock::Heading { level: 1, .. }
        ));
        assert!(matches!(document.blocks[1], ReaderBlock::Paragraph { .. }));
        let ReaderBlock::List {
            ordered: false,
            items,
        } = &document.blocks[2]
        else {
            panic!("expected unordered list");
        };
        assert_eq!(items.len(), 2);
        assert_eq!(text_of_blocks(&items[0].blocks).trim(), "One");
        assert_eq!(text_of_blocks(&items[1].blocks).trim(), "Two");
        assert!(matches!(document.blocks[3], ReaderBlock::Quote { .. }));
        assert!(matches!(
            &document.blocks[4],
            ReaderBlock::CodeBlock { text } if text.trim() == "let x = 1;"
        ));
        assert!(matches!(document.blocks[5], ReaderBlock::HorizontalRule));
        assert!(matches!(
            &document.blocks[6],
            ReaderBlock::Image { url, alt: Some(alt), .. }
                if url == "https://example.test/image.jpg" && alt == "Alt"
        ));
    }

    #[test]
    fn empty_and_image_only_headings_preserve_surrounding_content() {
        for content in [
            "Before\n\n# ![Alt](/image.jpg)\n\n##\n\nAfter",
            "<p>Before</p><h1><img src=\"/image.jpg\" alt=\"Alt\"></h1><h2></h2><p>After</p>",
        ] {
            let document = parse(content, "https://example.test/post");
            assert!(document.has_simplified_content);
            assert_eq!(document.blocks.len(), 3);
            assert!(matches!(
                &document.blocks[0],
                ReaderBlock::Paragraph { inlines } if inline_text(inlines) == "Before"
            ));
            assert!(matches!(
                &document.blocks[1],
                ReaderBlock::Image { url, alt: Some(alt), .. }
                    if url == "https://example.test/image.jpg" && alt == "Alt"
            ));
            assert!(matches!(
                &document.blocks[2],
                ReaderBlock::Paragraph { inlines } if inline_text(inlines) == "After"
            ));
        }
    }

    #[test]
    fn commonmark_inlines_links_and_autolinks_use_existing_semantics() {
        let document = parse(
            "Text with **bold**, *italic*, `code`, [link](/relative), and <https://example.test/autolink>.",
            "https://example.test/post",
        );
        let ReaderBlock::Paragraph { inlines } = &document.blocks[0] else {
            panic!("expected paragraph");
        };

        assert!(
            inlines
                .iter()
                .any(|inline| matches!(inline, ReaderInline::Bold { .. }))
        );
        assert!(
            inlines
                .iter()
                .any(|inline| matches!(inline, ReaderInline::Italic { .. }))
        );
        assert!(
            inlines
                .iter()
                .any(|inline| matches!(inline, ReaderInline::Code { text } if text == "code"))
        );
        assert!(
            inlines
                .iter()
                .any(|inline| matches!(inline, ReaderInline::Link { url, .. } if url == "https://example.test/relative"))
        );
        assert!(
            inlines
                .iter()
                .any(|inline| matches!(inline, ReaderInline::Link { url, .. } if url == "https://example.test/autolink"))
        );
    }

    #[test]
    fn commonmark_escapes_and_character_references_are_decoded() {
        let document = parse(r"\*literal\* &amp;", "https://example.test/post");
        assert!(matches!(
            &document.blocks[..],
            [ReaderBlock::Paragraph { inlines }] if inline_text(inlines) == "*literal* &"
        ));
    }

    #[test]
    fn commonmark_raw_html_uses_existing_content_safety_rules() {
        let document = parse(
            "**before** <script>alert(1)</script> <span>after</span> [bad](javascript:alert(1))",
            "https://example.test/post",
        );
        let ReaderBlock::Paragraph { inlines } = &document.blocks[0] else {
            panic!("expected paragraph");
        };
        let text = inline_text(inlines);

        assert!(text.contains("before"));
        assert!(text.contains("after"));
        assert!(text.contains("bad"));
        assert!(!text.contains("alert"));
        assert!(inlines.iter().all(|inline| !matches!(
            inline,
            ReaderInline::Link { url, .. } if url.starts_with("javascript:")
        )));
    }

    #[test]
    fn markdown_looking_text_inside_existing_html_remains_literal() {
        let document = parse("<p>**literal**</p>", "https://example.test/post");
        assert!(matches!(
            &document.blocks[..],
            [ReaderBlock::Paragraph { inlines }]
                if inline_text(inlines) == "**literal**"
                    && inlines.iter().all(|inline| matches!(inline, ReaderInline::Text { .. }))
        ));
    }

    #[test]
    fn commonmark_uses_existing_text_only_and_truncation_projection() {
        let content = "Read [link](/target).\n\n![Alt](/image.jpg)";
        let text_only = project(
            parse(content, "https://example.test/post"),
            DetailRenderingMode::TextOnly,
            None,
        );
        assert!(matches!(
            &text_only.blocks[..],
            [ReaderBlock::Paragraph { inlines }]
                if inline_text(inlines) == "Read link."
                    && inlines.iter().all(|inline| matches!(inline, ReaderInline::Text { .. }))
        ));

        let truncated = project(
            parse(content, "https://example.test/post"),
            DetailRenderingMode::Rendered,
            Some(4),
        );
        assert!(truncated.was_truncated);
    }

    #[test]
    fn text_only_omits_images_but_keeps_link_text() {
        let rendered = project(
            parse(
                "<p><a href=\"/link\">Read this</a></p><img src=\"/image.jpg\">",
                "https://example.test/post",
            ),
            DetailRenderingMode::TextOnly,
            None,
        );
        assert_eq!(rendered.blocks.len(), 1);
        assert!(
            matches!(&rendered.blocks[0], ReaderBlock::Paragraph { inlines } if inline_text(inlines) == "Read this" && inlines.iter().all(|inline| matches!(inline, ReaderInline::Text { .. })))
        );
    }

    #[test]
    fn rendered_projection_uses_enclosure_derived_image_as_fallback() {
        let persisted_image = crate::article::process(
            "<p>Article text</p>",
            "https://example.test/post",
            &[crate::article::EnclosureInput {
                url: "/cover.jpg".into(),
                mime_type: "image/jpeg".into(),
            }],
        )
        .image_url;
        let document = project_with_fallback_image(
            parse("<p>Article text</p>", "https://example.test/post"),
            DetailRenderingMode::Rendered,
            None,
            persisted_image.as_deref(),
        );

        assert!(
            matches!(&document.blocks[..], [ReaderBlock::Image { url, alt: None, link: None }, ReaderBlock::Paragraph { .. }] if url == "https://example.test/cover.jpg")
        );
    }

    #[test]
    fn rendered_projection_prepends_persisted_image_without_html_image() {
        let document = project_with_fallback_image(
            parse("<p>Article text</p>", "https://example.test/post"),
            DetailRenderingMode::Rendered,
            None,
            Some("https://images.test/hero.jpg"),
        );

        assert!(
            matches!(&document.blocks[0], ReaderBlock::Image { url, alt: None, link: None } if url == "https://images.test/hero.jpg")
        );
    }

    #[test]
    fn rendered_projection_does_not_duplicate_html_or_nested_images() {
        let document = project_with_fallback_image(
            parse(
                "<p>Article text</p><img src=\"/html.jpg\">",
                "https://example.test/post",
            ),
            DetailRenderingMode::Rendered,
            None,
            Some("https://images.test/fallback.jpg"),
        );
        assert_eq!(
            document
                .blocks
                .iter()
                .filter(|block| matches!(block, ReaderBlock::Image { .. }))
                .count(),
            1
        );

        assert!(contains_image(&[ReaderBlock::Quote {
            blocks: vec![ReaderBlock::List {
                ordered: false,
                items: vec![ReaderListItem {
                    blocks: vec![ReaderBlock::Image {
                        url: "https://images.test/nested.jpg".into(),
                        alt: None,
                        link: None,
                    }],
                    task_list_checked: None,
                }],
            }],
        }]));
    }

    #[test]
    fn text_only_projection_never_uses_persisted_image_fallback() {
        let document = project_with_fallback_image(
            parse("<p>Article text</p>", "https://example.test/post"),
            DetailRenderingMode::TextOnly,
            None,
            Some("https://images.test/hero.jpg"),
        );

        assert!(!contains_image(&document.blocks));
    }

    #[test]
    fn rendered_projection_without_any_image_remains_unchanged() {
        let parsed = parse("<p>Article text</p>", "https://example.test/post");
        assert_eq!(
            project(parsed.clone(), DetailRenderingMode::Rendered, None),
            project_with_fallback_image(parsed, DetailRenderingMode::Rendered, None, None)
        );
    }

    #[test]
    fn fallback_image_precedes_truncation_without_counting_as_text() {
        let document = project_with_fallback_image(
            parse("<p>One two three four</p>", "https://example.test/post"),
            DetailRenderingMode::Rendered,
            Some(7),
            Some("https://images.test/hero.jpg"),
        );

        assert!(document.was_truncated);
        assert!(
            matches!(&document.blocks[0], ReaderBlock::Image { url, .. } if url == "https://images.test/hero.jpg")
        );
        assert!(
            matches!(&document.blocks[1], ReaderBlock::Paragraph { inlines } if inline_text(inlines) == "One")
        );
    }

    #[test]
    fn plaintext_content_projects_as_a_paragraph_in_both_modes() {
        let content = "His performance as Frank-N-Furter, the cross-dressing mad scientist of “The Rocky Horror Picture Show,” was ahead of its time.";
        for mode in [DetailRenderingMode::Rendered, DetailRenderingMode::TextOnly] {
            let document = project(parse(content, "https://example.test/post"), mode, None);
            assert!(
                matches!(&document.blocks[..], [ReaderBlock::Paragraph { inlines }] if inline_text(inlines) == content)
            );
        }
    }

    #[test]
    fn plaintext_variants_do_not_require_html_markup() {
        for (input, expected) in [
            ("Simple plain text", "Simple plain text"),
            ("First line\nSecond line", "First line\nSecond line"),
            (
                "  Surrounded by whitespace  ",
                "  Surrounded by whitespace  ",
            ),
            ("A & B, 1 < 2, and 3 > 2", "A & B, 1 < 2, and 3 > 2"),
        ] {
            let document = parse(input, "https://example.test/post");
            assert!(
                matches!(&document.blocks[..], [ReaderBlock::Paragraph { inlines }] if inline_text(inlines) == expected)
            );
        }
        assert!(
            parse(" \n\t ", "https://example.test/post")
                .blocks
                .is_empty()
        );
    }

    #[test]
    fn plaintext_content_uses_existing_truncation() {
        let document = project(
            parse("One two three four", "https://example.test/post"),
            DetailRenderingMode::Rendered,
            Some(7),
        );
        assert!(document.was_truncated);
        assert!(
            matches!(&document.blocks[..], [ReaderBlock::Paragraph { inlines }] if inline_text(inlines) == "One")
        );
    }

    #[test]
    fn html_and_ignored_only_html_are_not_treated_as_plaintext() {
        let html = parse(
            "<p>Normal <strong>HTML</strong></p>",
            "https://example.test/post",
        );
        assert!(matches!(&html.blocks[..], [ReaderBlock::Paragraph { .. }]));
        assert!(
            parse(
                "<script>hidden()</script><style>.hidden {}</style>",
                "https://example.test/post"
            )
            .blocks
            .is_empty()
        );
    }

    #[test]
    fn rendered_projection_preserves_nested_inline_semantics() {
        let document = project(
            parse(
                "<p>Before <strong>bold <em>italic</em></strong> <a href=\"/link\"><strong>linked</strong></a> after <code>x &lt; y</code>.</p>",
                "https://example.test/post",
            ),
            DetailRenderingMode::Rendered,
            None,
        );
        let ReaderBlock::Paragraph { inlines } = &document.blocks[0] else {
            panic!("expected paragraph");
        };
        assert!(
            matches!(&inlines[1], ReaderInline::Bold { inlines } if matches!(&inlines[1], ReaderInline::Italic { .. }))
        );
        assert!(
            matches!(&inlines[3], ReaderInline::Link { url, inlines } if url == "https://example.test/link" && matches!(&inlines[0], ReaderInline::Bold { .. }))
        );
        assert!(
            inlines
                .iter()
                .any(|inline| matches!(inline, ReaderInline::Code { text } if text == "x < y"))
        );
    }

    #[test]
    fn malformed_wrappers_ignore_non_content_and_truncate_nested_blocks() {
        let document = project(
            parse(
                "<custom-wrap><p>Useful <span>text</span><script>bad()</script><style>.bad{}</style></p><blockquote><ul><li>First item</li><li>Second item</li></ul></blockquote><iframe></iframe>",
                "https://example.test/post",
            ),
            DetailRenderingMode::Rendered,
            Some(6),
        );
        assert!(document.has_simplified_content);
        assert!(document.was_truncated);
        assert!(matches!(document.blocks[0], ReaderBlock::Paragraph { .. }));
        assert!(
            inline_text(match &document.blocks[0] {
                ReaderBlock::Paragraph { inlines } => inlines,
                _ => unreachable!(),
            })
            .contains("Useful")
        );
        assert!(!format!("{:?}", document.blocks).contains("bad()"));
    }

    #[test]
    fn parser_preserves_images_nested_in_paragraphs() {
        let document = parse(
            "<p>Before <img src=\"/image.jpg\" alt=\"Image\"> after</p>",
            "https://example.test/post",
        );
        assert!(matches!(document.blocks[0], ReaderBlock::Paragraph { .. }));
        assert!(matches!(document.blocks[1], ReaderBlock::Image { .. }));
        assert!(matches!(document.blocks[2], ReaderBlock::Paragraph { .. }));
    }

    #[test]
    fn truncation_prefers_complete_blocks_and_cuts_large_blocks_at_words() {
        let document = project(
            parse(
                "<p>Short text</p><img src=\"/before.jpg\"><p>A very long sentence that continues.</p><p>After</p>",
                "https://example.test/",
            ),
            DetailRenderingMode::Rendered,
            Some(15),
        );
        assert!(document.was_truncated);
        assert_eq!(document.blocks.len(), 3);
        assert!(matches!(document.blocks[1], ReaderBlock::Image { .. }));
        assert_eq!(block_text_len(&document.blocks[2]), 1);
    }

    #[test]
    fn wordpress_fixture_preserves_content_and_simplifies_product_table() {
        let document = project_with_fallback_image(
            parse(
                include_str!("../tests/wordpress_reader_fixture.html"),
                "https://publisher.test/posts/grinders",
            ),
            DetailRenderingMode::Rendered,
            None,
            Some("https://images.test/fallback.jpg"),
        );
        assert!(document.has_simplified_content);
        assert!(document.blocks.iter().any(|block| matches!(block, ReaderBlock::Image { url, .. } if url == "https://publisher.test/images/lead.jpg")));
        let text = document
            .blocks
            .iter()
            .map(|block| match block {
                ReaderBlock::Paragraph { inlines } => inline_text(inlines),
                _ => String::new(),
            })
            .collect::<String>();
        assert!(text.contains("best coffee grinders"));
        assert!(text.contains("Grinder A"));
        assert!(text.contains("affiliate commission"));
        assert!(document.blocks.iter().any(|block| matches!(block, ReaderBlock::Image { link: Some(link), .. } if link == "https://shop.test/grinder-a")));
        assert!(!document.blocks.iter().any(|block| matches!(block, ReaderBlock::Image { url, .. } if url == "https://images.test/fallback.jpg")));

        let text_only = project(
            parse(
                include_str!("../tests/wordpress_reader_fixture.html"),
                "https://publisher.test/posts/grinders",
            ),
            DetailRenderingMode::TextOnly,
            Some(120),
        );
        assert!(text_only.was_truncated);
        assert!(
            !text_only
                .blocks
                .iter()
                .any(|block| matches!(block, ReaderBlock::Image { .. }))
        );
        let has_flat_paragraph = text_only.blocks.iter().any(|block| {
            matches!(block, ReaderBlock::Paragraph { inlines } if inlines.iter().all(|inline| matches!(inline, ReaderInline::Text { .. })))
        });
        assert!(has_flat_paragraph);
    }
}
