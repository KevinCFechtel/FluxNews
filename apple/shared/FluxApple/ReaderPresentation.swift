import Foundation
import SwiftUI

enum ReaderPresentationKind: Equatable { case sheet, inspector }

enum AdaptivePresentation: Equatable {
    case compact
    case regular

    var usesPersistentSplitNavigation: Bool {
        self == .regular
    }

    var readerPresentationKind: ReaderPresentationKind {
        self == .regular ? .inspector : .sheet
    }
}

enum AdaptivePresentationPolicy {
    /// Persistent split navigation belongs to a tablet-sized canvas, not to a
    /// phone turned sideways.
    ///
    /// A phone in landscape reports regular *width* but compact *height*; an
    /// iPad reports regular for both, and so does a foldable that is open.
    /// Deciding on both classes therefore separates "wide enough" from "wide
    /// because it is lying down" — and covers every form factor, including a
    /// folding phone in either state, without naming a single device.
    static func presentation(
        horizontalSizeClass: UserInterfaceSizeClass?,
        verticalSizeClass: UserInterfaceSizeClass?
    ) -> AdaptivePresentation {
        horizontalSizeClass == .regular && verticalSizeClass == .regular ? .regular : .compact
    }
}

enum AdaptiveShellTransitionPolicy {
    static func navigationSheetPresented(after presentation: AdaptivePresentation, wasPresented: Bool) -> Bool {
        presentation.usesPersistentSplitNavigation ? false : wasPresented
    }

    static func splitColumnVisibility(after presentation: AdaptivePresentation) -> NavigationSplitViewVisibility {
        presentation.usesPersistentSplitNavigation ? .automatic : .detailOnly
    }

    static func constrainedSplitColumnVisibility(
        requested: NavigationSplitViewVisibility,
        presentation: AdaptivePresentation
    ) -> NavigationSplitViewVisibility {
        presentation.usesPersistentSplitNavigation ? requested : .detailOnly
    }
}

enum ReaderDocumentNotice {
    static func text(simplified: Bool, truncated: Bool) -> String? {
        switch (simplified, truncated) {
        case (true, true): String(localized: "Some content was simplified and truncated")
        case (true, false): String(localized: "Some content was simplified")
        case (false, true): String(localized: "Some content was truncated")
        case (false, false): nil
        }
    }
}

struct ReaderArticleHeader: View {
    private static let dateFormatter = ISO8601DateFormatter()
    let article: ArticleSummary

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(article.feedTitle).font(.subheadline).foregroundStyle(.secondary)
            Text(article.title).font(.title2.bold()).textSelection(.enabled)
            if let date = Self.dateFormatter.date(from: article.publishedAt) {
                Text(date.formatted(date: .long, time: .shortened)).font(.caption).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: 680, alignment: .leading)
        .padding(.horizontal, 24)
        .padding(.vertical, 20)
        .frame(maxWidth: .infinity, alignment: .center)
    }
}

struct ReaderDocumentContent: View {
    let document: ReaderDocument
    let openOriginal: (() -> Void)?
    let contentPadding: CGFloat

    init(
        document: ReaderDocument,
        openOriginal: (() -> Void)?,
        contentPadding: CGFloat = 24
    ) {
        self.document = document
        self.openOriginal = openOriginal
        self.contentPadding = contentPadding
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            ReaderBlocksView(blocks: document.blocks)
            if let notice = ReaderDocumentNotice.text(
                simplified: document.hasSimplifiedContent,
                truncated: document.wasTruncated
            ) {
                HStack(spacing: 4) {
                    Text(notice)
                    if let openOriginal {
                        Text("·").foregroundStyle(.tertiary)
                        Button("Open Original", action: openOriginal)
                            .buttonStyle(.borderless)
                    }
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
                .padding(.top, 8)
            }
        }
        .frame(maxWidth: 680, alignment: .leading)
        .padding(contentPadding)
        .frame(maxWidth: .infinity, alignment: .center)
    }

}

enum ReaderInlinePresentation {
    static func text(_ inlines: [ReaderInline]) -> AttributedString {
        inlines.reduce(into: AttributedString()) { result, inline in
            switch inline {
            case let .text(text): result += AttributedString(text)
            case let .bold(inlines):
                var attributed = text(inlines)
                addingInlinePresentationIntent(.stronglyEmphasized, to: &attributed)
                result += attributed
            case let .italic(inlines):
                var attributed = text(inlines)
                addingInlinePresentationIntent(.emphasized, to: &attributed)
                result += attributed
            case let .code(text):
                var attributed = AttributedString(text)
                attributed.font = .system(.body, design: .monospaced)
                result += attributed
            case let .link(url, inlines):
                var attributed = text(inlines)
                attributed.link = URL(string: url)
                result += attributed
            case let .strikethrough(inlines):
                var attributed = text(inlines)
                attributed.strikethroughStyle = .single
                result += attributed
            }
        }
    }

    private static func addingInlinePresentationIntent(
        _ intent: InlinePresentationIntent,
        to attributed: inout AttributedString
    ) {
        let updatedRuns = attributed.runs.map { run in
            (run.range, (run.inlinePresentationIntent ?? []).union(intent))
        }
        for (range, updatedIntent) in updatedRuns {
            attributed[range].inlinePresentationIntent = updatedIntent
        }
    }
}

// .checkbox is macOS-only. iOS keeps the read-only Toggle and its state
// semantics while drawing the marker with an available symbol.
#if !os(macOS)
private struct ReaderTaskCheckboxToggleStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Image(systemName: configuration.isOn ? "checkmark.square.fill" : "square")
            .foregroundStyle(.secondary)
            .frame(width: 20, height: 20)
    }
}
#endif

private struct ReaderBlocksView: View {
    let blocks: [ReaderBlock]
    let paragraphFont: Font?

    init(blocks: [ReaderBlock], paragraphFont: Font? = nil) {
        self.blocks = blocks
        self.paragraphFont = paragraphFont
    }

    var body: some View {
        ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in blockView(block) }
    }

    @ViewBuilder
    private func blockView(_ block: ReaderBlock) -> some View {
        switch block {
        case let .paragraph(inlines):
            Text(ReaderInlinePresentation.text(inlines)).font(paragraphFont ?? .body).fixedSize(horizontal: false, vertical: true)
        case let .heading(level, inlines):
            Text(ReaderInlinePresentation.text(inlines)).font(level <= 1 ? .title2.bold() : level == 2 ? .title3.bold() : .headline).fixedSize(horizontal: false, vertical: true)
        case let .image(url, alt, link):
            ReaderImage(url: url, alt: alt, link: link)
        case let .listBlock(ordered, items):
            VStack(alignment: .leading, spacing: 8) {
                ForEach(Array(items.enumerated()), id: \.offset) { index, item in
                    HStack(alignment: .top, spacing: 8) {
                        if ordered {
                            Text("\(index + 1).").foregroundStyle(.secondary)
                        }
                        if let checked = item.taskListChecked {
                            #if os(macOS)
                            Toggle(isOn: .constant(checked), label: { EmptyView() })
                                .toggleStyle(.checkbox)
                                .disabled(true)
                                .frame(width: 20, height: 20)
                                .accessibilityLabel(Text(readerBlocksText(item.blocks)))
                            #else
                            Toggle(isOn: .constant(checked), label: { EmptyView() })
                                .toggleStyle(ReaderTaskCheckboxToggleStyle())
                                .disabled(true)
                                .accessibilityLabel(Text(readerBlocksText(item.blocks)))
                            #endif
                        } else if !ordered {
                            Text("•").foregroundStyle(.secondary)
                        }
                        ReaderBlocksView(blocks: item.blocks, paragraphFont: paragraphFont)
                    }
                }
            }
            .padding(.leading, 12)
        case let .definitionList(items):
            VStack(alignment: .leading, spacing: 12) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    VStack(alignment: .leading, spacing: 6) {
                        ReaderBlocksView(blocks: item.term, paragraphFont: .headline)
                        ForEach(Array(item.definitions.enumerated()), id: \.offset) { _, definition in
                            ReaderBlocksView(blocks: definition.blocks)
                                .padding(.leading, 16)
                        }
                    }
                }
            }
        case let .quote(blocks):
            ReaderBlocksView(blocks: blocks, paragraphFont: paragraphFont)
                .padding(.leading, 16)
                .overlay(alignment: .leading) { Rectangle().fill(.secondary.opacity(0.45)).frame(width: 3) }
                .foregroundStyle(.secondary)
        case let .codeBlock(text):
            Text(text)
                .font(.system(.body, design: .monospaced))
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
                .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 6))
        case .horizontalRule:
            Divider().padding(.vertical, 4)
        case let .externalContent(url, label):
            if let url = URL(string: url) { Link(label ?? url.absoluteString, destination: url).lineLimit(2) }
        }
    }

    private func readerInlinePlainText(_ inlines: [ReaderInline]) -> String {
        inlines.map { inline in
            switch inline {
            case let .text(text), let .code(text):
                text
            case let .bold(inlines), let .italic(inlines), let .link(_, inlines), let .strikethrough(inlines):
                readerInlinePlainText(inlines)
            }
        }.joined()
    }

    private func readerBlocksText(_ blocks: [ReaderBlock]) -> String {
        blocks.map { block in
            switch block {
            case let .paragraph(inlines), let .heading(_, inlines):
                readerInlinePlainText(inlines)
            case let .image(_, alt, _):
                alt ?? ""
            case let .listBlock(_, items):
                items.map { readerBlocksText($0.blocks) }.joined(separator: " ")
            case let .quote(blocks):
                readerBlocksText(blocks)
            case let .codeBlock(text):
                text
            case .horizontalRule:
                ""
            case let .externalContent(url, label):
                label ?? url
            case let .definitionList(items):
                items.map { item in
                    let definitions = item.definitions.map { readerBlocksText($0.blocks) }.joined(separator: " ")
                    return [readerBlocksText(item.term), definitions].joined(separator: " ")
                }.joined(separator: " ")
            }
        }.joined(separator: " ")
    }
}

private struct ReaderImage: View {
    let url: String
    let alt: String?
    let link: String?

    var body: some View {
        Group {
            if let link, let destination = URL(string: link) {
                Link(destination: destination) { imageContent }
            } else {
                imageContent
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityLabel(alt ?? String(localized: "Article image"))
    }

    @ViewBuilder
    private var imageContent: some View {
        if let imageURL = URL(string: url) {
            AsyncImage(url: imageURL) { phase in
                switch phase {
                case let .success(image): image.resizable().scaledToFit()
                case .failure: fallback
                default: ProgressView().frame(height: 120)
                }
            }
        } else {
            fallback
        }
    }

    @ViewBuilder
    private var fallback: some View {
        if let link, let destination = URL(string: link) {
            Link(alt?.isEmpty == false ? alt! : String(localized: "Open image"), destination: destination)
                .padding(12)
                .background(Color.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 6))
        }
    }
}
