/**
 * node --test does not resolve the app's extensionless imports or the @ocd/matchview
 * alias, and matchview's own specifiers are ".js" for the files that are ".ts" here.
 * Registered by online_turn.test.ts before it loads the app modules.
 */
import { URL } from 'node:url'

const MATCHVIEW = new URL('../matchview/index.ts', import.meta.url).href

function hasExt(specifier) {
  return /\.[a-zA-Z0-9]+$/.test(specifier)
}

export async function resolve(specifier, context, nextResolve) {
  if (specifier === '@ocd/matchview') return nextResolve(MATCHVIEW, context)
  if (specifier.startsWith('.') && specifier.endsWith('.js')) {
    try {
      return await nextResolve(specifier.slice(0, -3) + '.ts', context)
    } catch {
      /* a real .js file: fall through */
    }
  }
  if ((specifier.startsWith('./') || specifier.startsWith('../')) && !hasExt(specifier)) {
    try {
      return await nextResolve(specifier + '.ts', context)
    } catch {
      /* directory barrel */
    }
    try {
      return await nextResolve(specifier + '/index.ts', context)
    } catch {
      /* give the original error */
    }
  }
  return nextResolve(specifier, context)
}
