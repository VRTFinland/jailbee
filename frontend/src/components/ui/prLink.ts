import type {ContainerCardData} from "../../protocol"

/** The pull request's page, or null when its repository is not known. */
export function prLink({slug, number}: NonNullable<ContainerCardData["pr"]>): string | null {
    return slug ? `https://github.com/${slug}/pull/${number}` : null
}
