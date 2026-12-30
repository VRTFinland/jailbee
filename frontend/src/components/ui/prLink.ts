import type {ContainerCardData} from "../../protocol"

/** GitHub's own form of an owner and repository, as the server checks it. */
const SLUG = /^(?!-)[A-Za-z0-9-]{1,39}\/(?!\.{1,2}$)[A-Za-z0-9._-]{1,100}$/

/** The pull request's page, or null when its repository is not known. */
export function prLink({slug, number}: NonNullable<ContainerCardData["pr"]>): string | null {
    return slug && SLUG.test(slug) && Number.isSafeInteger(number) && number > 0 ? `https://github.com/${slug}/pull/${number}` : null
}
