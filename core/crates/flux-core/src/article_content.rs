use std::borrow::Cow;

use pulldown_cmark::{Event, LinkType, Options, Parser, Tag, html};

/// Returns transient HTML for detected CommonMark content and the unchanged
/// original input otherwise. The original article content is never replaced.
///
/// The first detected construct selects the format. In particular, raw HTML
/// before any Markdown construct retains the established HTML path. This
/// keeps existing HTML fragments containing Markdown-looking literal text
/// stable. Only the explicitly supported extensions are enabled; other GFM and
/// publisher-specific extensions remain literal.
pub(crate) fn processing_html(content: &str) -> Cow<'_, str> {
    markdown_html(content).map_or_else(|| Cow::Borrowed(content), Cow::Owned)
}

pub(crate) fn contains_html_markup(input: &str) -> bool {
    first_html5_markup_offset(input).is_some()
}

fn first_html5_markup_offset(input: &str) -> Option<usize> {
    let bytes = input.as_bytes();
    for (index, _) in input.char_indices() {
        if bytes[index] != b'<' {
            continue;
        }
        let remainder = &input[index..];
        if remainder.starts_with("<!--") {
            if remainder.contains("-->") {
                return Some(index);
            }
        } else if remainder
            .get(..9)
            .is_some_and(|prefix| prefix.eq_ignore_ascii_case("<!doctype"))
        {
            if remainder
                .as_bytes()
                .get(9)
                .is_some_and(|byte| byte.is_ascii_whitespace() || *byte == b'>')
                && remainder.contains('>')
            {
                return Some(index);
            }
        } else if let Some(tag) = remainder.strip_prefix("</") {
            if tag.as_bytes().first().is_some_and(u8::is_ascii_alphabetic)
                && tag.find('>').is_some_and(|end| !tag[..end].contains('<'))
            {
                return Some(index);
            }
        } else if let Some(first) = remainder.as_bytes().get(1) {
            let after_open = &remainder[1..];
            if first.is_ascii_alphabetic()
                && after_open
                    .find('>')
                    .is_some_and(|end| !after_open[..end].contains('<'))
            {
                return Some(index);
            }
        }
    }
    None
}

fn markdown_options() -> Options {
    Options::ENABLE_TABLES
        | Options::ENABLE_STRIKETHROUGH
        | Options::ENABLE_TASKLISTS
        | Options::ENABLE_HEADING_ATTRIBUTES
        | Options::ENABLE_YAML_STYLE_METADATA_BLOCKS
        | Options::ENABLE_PLUSES_DELIMITED_METADATA_BLOCKS
        | Options::ENABLE_DEFINITION_LIST
}

fn markdown_html(content: &str) -> Option<String> {
    let parser = Parser::new_ext(content, markdown_options());
    // Unused definitions emit no event of their own, but CommonMark removes
    // them from the rendered document. Their source spans participate in the
    // same format-order decision as every other Markdown construct.
    let mut first_markdown = parser
        .reference_definitions()
        .iter()
        .map(|(_, definition)| definition.span.start)
        .min();
    if let Some(escape) = first_backslash_escape(content) {
        record_first(&mut first_markdown, escape);
    }
    let mut first_commonmark_raw_html = None;
    let html5_markup = first_html5_markup_offset(content);
    let mut html5_markup_is_autolink = false;
    let mut allow_html5_tie = false;
    let mut paragraph_count = 0_usize;
    let parser = parser
        .into_offset_iter()
        .inspect(|(event, range)| {
            match event {
                Event::Start(Tag::HtmlBlock) | Event::Html(_) | Event::InlineHtml(_) => {
                    record_first(&mut first_commonmark_raw_html, range.start);
                }
                Event::Start(Tag::Link { link_type, .. })
                    if matches!(*link_type, LinkType::Autolink | LinkType::Email) =>
                {
                    record_first(&mut first_markdown, range.start);
                    if html5_markup
                        .is_some_and(|offset| range.start <= offset && offset < range.end)
                    {
                        html5_markup_is_autolink = true;
                    }
                }
                Event::Start(Tag::CodeBlock(_)) => {
                    record_first(&mut first_markdown, range.start);
                    if html5_markup == Some(range.start) {
                        allow_html5_tie = true;
                    }
                }
                Event::Start(Tag::Paragraph) => {
                    paragraph_count += 1;
                    // Multiple paragraphs are meaningful CommonMark even when
                    // they contain no emphasis or other inline markup. A single
                    // plain paragraph stays on the literal plaintext path.
                    if paragraph_count == 2 {
                        record_first(&mut first_markdown, range.start);
                    }
                }
                Event::Text(text) => {
                    if let Some(source) = content.get(range.start..range.end) {
                        let transformed: &str = text.as_ref();
                        // Entities can produce Text events only. Compare the
                        // actual source and parsed text instead of maintaining
                        // an incomplete entity validator here. Backslash escapes
                        // are located separately because the parser can exclude
                        // the removed backslash from the emitted source range.
                        if source != transformed && source.contains('&') {
                            record_first(&mut first_markdown, range.start);
                        }
                    }
                }
                Event::SoftBreak | Event::End(_) => {}
                _ => record_first(&mut first_markdown, range.start),
            }
        })
        .map(|(event, _)| event);
    let mut html_output = String::new();
    html::push_html(&mut html_output, parser);

    let first_html5_raw = if html5_markup_is_autolink {
        None
    } else {
        html5_markup
    };
    let markdown_precedes_html = first_markdown.is_some_and(|markdown| {
        // CommonMark's own raw-HTML detection wins ties. The established HTML5
        // heuristic does too, except for an explicit CodeBlock at the same
        // offset: indentation places that block and its HTML-looking content
        // at the same byte position.
        first_commonmark_raw_html.is_none_or(|html| markdown < html)
            && first_html5_raw
                .is_none_or(|html| markdown < html || (markdown == html && allow_html5_tie))
    });
    markdown_precedes_html.then_some(html_output)
}

fn first_backslash_escape(content: &str) -> Option<usize> {
    let bytes = content.as_bytes();
    (0..bytes.len().saturating_sub(1))
        .find(|index| bytes[*index] == b'\\' && bytes[*index + 1].is_ascii_punctuation())
}

fn record_first(first: &mut Option<usize>, candidate: usize) {
    if (*first).is_none_or(|current| candidate < current) {
        *first = Some(candidate);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn assert_original(content: &str) {
        assert!(matches!(processing_html(content), Cow::Borrowed(_)));
    }

    fn converted(content: &str) -> String {
        match processing_html(content) {
            Cow::Owned(html) => html,
            Cow::Borrowed(_) => panic!("expected Markdown conversion for {content:?}"),
        }
    }

    #[test]
    fn html_and_single_paragraph_plaintext_stay_on_their_existing_paths() {
        for content in [
            "<p>HTML <strong>content</strong></p>",
            "<p>**literal**</p>",
            "<span>**literal**</span>",
            "Simple plain text",
            r"\a",
            "First line\nSecond line",
            "  Surrounded by whitespace  ",
            "A & B, 1 < 2, and 3 > 2",
            "  &bogus;  ",
            "  &#12345678;  ",
            "  &#x1234567;  ",
            " \n\t ",
        ] {
            assert_original(content);
        }
    }

    #[test]
    fn commonmark_constructs_are_converted() {
        let html = converted("# Heading\n\nText with **bold** and `code`.");
        assert!(html.contains("<h1>Heading</h1>"));
        assert!(html.contains("<strong>bold</strong>"));
        assert!(html.contains("<code>code</code>"));
    }

    #[test]
    fn selected_inline_and_block_extensions_are_converted() {
        assert!(converted("~~literal~~").contains("<del>literal</del>"));

        let table = converted("| A | B |\n| --- | --- |\n| C | D |");
        assert!(table.contains("<table>"));
        assert!(table.contains("<th>A</th>"));
        assert!(table.contains("<td>C</td>"));

        let definitions = converted("apple\n:   red fruit");
        assert!(definitions.contains("<dl>"));
        assert!(definitions.contains("<dt>apple</dt>"));
        assert!(definitions.contains("<dd>red fruit</dd>"));

        let tasks = converted("- [ ] foo\n- [x] bar");
        assert!(tasks.contains("disabled=\"\" type=\"checkbox\""));
        assert!(tasks.contains("checked=\"\""));
    }

    #[test]
    fn unselected_extensions_remain_literal() {
        let html = converted("# Heading\n\n[[wiki]] $math$ ^sup^ \"quote\" ...");
        assert!(html.contains("[[wiki]]"));
        assert!(html.contains("$math$"));
        assert!(html.contains("^sup^"));
        assert!(html.contains("\"quote\" ..."));
        assert!(!html.contains("<sup>"));
        assert!(!html.contains("“"));
        assert!(!html.contains("…"));
    }

    #[test]
    fn metadata_is_suppressed_and_heading_attributes_are_transient() {
        for content in ["---\ntitle: example\n---\n", "+++\ntitle: example\n+++\n"] {
            assert!(converted(content).trim().is_empty());
        }
        let html = converted("---\ntitle: example\n---\n\n# Body");
        assert!(!html.contains("title: example"));
        assert!(html.contains("<h1>Body</h1>"));

        let unclosed = converted("---\ntitle: example\n");
        assert!(unclosed.contains("<hr />"));
        assert!(unclosed.contains("title: example"));
        assert_original("<span>raw</span>\n\n---\ntitle: example\n---");

        let heading = converted("# Title {#ident .large key=value}");
        assert!(heading.contains("id=\"ident\""));
        assert!(heading.contains("class=\"large\""));
        assert!(heading.contains("key=\"value\""));
        assert!(heading.contains(">Title</h1>"));
        assert!(!heading.contains("{#ident"));
    }

    #[test]
    fn paragraphs_text_transforms_and_autolinks_are_markdown() {
        assert!(converted("First\n\nSecond").contains("<p>First</p>"));
        assert!(converted(r"\*literal\*").contains("*literal*"));
        assert!(converted("Fish &amp; Chips").contains("Fish &amp; Chips"));
        assert!(converted("&#65;").contains("A"));
        assert!(
            converted("<https://example.test/path>").contains("href=\"https://example.test/path\"")
        );
    }

    #[test]
    fn unused_reference_definitions_are_markdown_and_disappear() {
        let html = converted("Text\n\n[foo]: /url");
        assert!(html.contains("<p>Text</p>"));
        assert!(!html.contains("[foo]:"));
        assert!(converted("[foo]: /url").trim().is_empty());
        assert_original("<span>raw</span>\n\n[foo]: /url");
    }

    #[test]
    fn indented_code_is_not_reclassified_as_html() {
        let html = converted("    <span>");
        assert!(html.contains("<pre><code>"));
        assert!(html.contains("&lt;span&gt;"));
    }

    #[test]
    fn raw_html_order_preserves_existing_html_and_allows_markdown_first() {
        assert_original("<span>raw</span> **literal**");
        assert_original(r"<span>raw</span> \*literal\*");
        assert_original(r#"<span @note="\*">raw</span>"#);
        assert_original("First\n\n<span @note=\"x\">raw</span>");

        let html = converted("**bold** <span>raw</span>");
        assert!(html.contains("<strong>bold</strong>"));
        assert!(html.contains("<span>raw</span>"));
        let html = converted(r"\*literal\* <span>raw</span>");
        assert!(html.contains("*literal*"));
        assert!(html.contains("<span>raw</span>"));
    }
}
